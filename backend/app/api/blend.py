"""同一批次库存快照下的只读配煤情景、化验血缘与同口径燃料成本比较。"""
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.config import settings
from app.models.stock_in import StockIn
from app.schemas.quantity import MovementQuantity
from app.services.blend_cost import (
    STD_COAL_KCAL_PER_KG,
    DeclaredPricing,
    DeliveryScope,
    OrderCostLink,
    TaxScope,
    UnitPriceCny,
    build_quote_map,
    compare_exact_costs,
    read_procurement_prices,
    summarize_plan_cost,
)
from app.services.blend_emission import (
    EmissionControl,
    resolve_emission_limit,
    summarize_plan_emission,
)
from app.services.blend_combustion import (
    CombustionControl,
    build_volatile_map,
    resolve_combustion_context,
    summarize_plan_combustion,
)
from app.services.blend_lab import LabLink, read_assays
from app.services.inventory_quantity import stored_quantity
from app.utils.helpers import api_response

router = APIRouter(prefix="/api/blends", tags=["配煤情景"])


class Portion(BaseModel):
    batch_id: Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]
    tonnes: MovementQuantity


class Comparison(BaseModel):
    unit: Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
    # The yard stores quality labels without laboratory basis metadata.
    quality_basis: Literal["operator_confirmed_as_received"]
    minimum_kcal_kg: Annotated[float, Field(strict=True, gt=0, le=10000)]
    maximum_sulfur_pct: Annotated[float, Field(strict=True, ge=0, le=100)]
    plan_a: Annotated[list[Portion], Field(min_length=1, max_length=100)]
    plan_b: Annotated[list[Portion], Field(min_length=1, max_length=100)]
    pricing: DeclaredPricing | None = None
    emission_control: EmissionControl | None = None
    combustion_control: CombustionControl | None = None

    @model_validator(mode="after")
    def comparable(self):
        totals = []
        for plan in (self.plan_a, self.plan_b):
            if len({p.batch_id for p in plan}) != len(plan):
                raise ValueError("同一方案不能重复选择一个批次")
            totals.append(sum(Decimal(str(p.tonnes)) for p in plan))
        if totals[0] != totals[1]:
            raise ValueError("两方案总吨数必须相等")
        if self.pricing is not None:
            quoted = [q.yard_batch_id for q in self.pricing.quotes]
            used = {p.batch_id for p in self.plan_a + self.plan_b}
            if len(set(quoted)) != len(quoted) or set(quoted) != used:
                raise ValueError("每个使用的煤场批次须提供唯一的同口径单价")
        return self


def evaluate(
    plan,
    batches,
    limits,
    assays=None,
    prices: dict[int, Decimal] | None = None,
    max_std_coal_price: Decimal | None = None,
    emission_spec: tuple[EmissionControl, Decimal] | None = None,
    combustion_spec: tuple[CombustionControl, dict, dict] | None = None,
):
    issues = []
    heat = sulfur = cost = Decimal(0)
    total = sum(Decimal(str(p.tonnes)) for p in plan)
    complete = True
    for p in plan:
        row = batches.get(p.batch_id)
        if row is None:
            issues.append(f"批次 {p.batch_id} 不存在")
            complete = False
            continue
        mass = Decimal(str(p.tonnes))
        if mass > stored_quantity(row.remaining_quantity):
            issues.append(f"批次 {row.stockin_no} 库存不足")
        heat_value, sulfur_value = row.calorific_value, row.sulfur
        if assays is not None:
            assay, sulfur_value = assays[p.batch_id]
            heat_value = assay.calorific_value_net
        if not (
            heat_value is not None
            and 0 < heat_value <= 10000
            and sulfur_value is not None
            and 0 <= sulfur_value <= 100
        ):
            issues.append(f"批次 {row.stockin_no} 缺少有效热值或硫分")
            complete = False
            continue
        heat += mass * Decimal(str(heat_value))
        sulfur += mass * Decimal(str(sulfur_value))
        if prices is not None:
            cost += mass * prices[p.batch_id]
    emission_summary = None
    combustion_summary = None
    if complete:
        if heat < Decimal(str(limits.minimum_kcal_kg)) * total:
            issues.append("低于最低热值")
        if sulfur > Decimal(str(limits.maximum_sulfur_pct)) * total:
            issues.append("超过硫分上限")
        if prices is not None and max_std_coal_price is not None:
            if cost * STD_COAL_KCAL_PER_KG > max_std_coal_price * heat:
                issues.append("超过标煤单价上限")
        if emission_spec is not None:
            emission_summary, exceeds = summarize_plan_emission(
                total, sulfur, emission_spec[0], emission_spec[1]
            )
            if exceeds:
                issues.append("预计净烟气SO2超排放限值")
        if combustion_spec is not None:
            combustion_summary, comb_reasons = summarize_plan_combustion(
                plan, combustion_spec[1], combustion_spec[0], combustion_spec[2]
            )
            issues.extend(comb_reasons)
    result = dict(
        feasible=not issues,
        reasons=issues,
        tonnes=float(total),
        kcal_kg=float(heat / total) if complete else None,
        sulfur_pct=float(sulfur / total) if complete else None,
    )
    exact = None
    if prices is not None:
        result["cost"] = summarize_plan_cost(total, heat, cost) if complete else None
        if complete:
            exact = (total, heat, cost)
    if emission_spec is not None:
        result["emission"] = emission_summary
    if combustion_spec is not None:
        result["combustion"] = combustion_summary
    return result, exact


def _run_comparison(
    request,
    batches,
    assays=None,
    prices=None,
    tax_scope=None,
    delivery_scope=None,
    max_std=None,
    emission_spec=None,
    emission_provenance=None,
    combustion_spec=None,
    combustion_provenance=None,
):
    res_a, exact_a = evaluate(
        request.plan_a, batches, request, assays, prices, max_std, emission_spec, combustion_spec
    )
    res_b, exact_b = evaluate(
        request.plan_b, batches, request, assays, prices, max_std, emission_spec, combustion_spec
    )
    payload = dict(scenario=request.model_dump(exclude_none=True), plan_a=res_a, plan_b=res_b)
    if prices is not None:
        payload["cost_comparison"] = compare_exact_costs(exact_a, exact_b, tax_scope, delivery_scope)
    if emission_provenance is not None:
        payload["emission_standard"] = emission_provenance
    if combustion_provenance is not None:
        payload["combustion_provenance"] = combustion_provenance
    return payload


@router.post("/compare")
def compare(request: Comparison, db: Session = Depends(get_db), _=Depends(get_current_user)):
    emission_spec = emission_prov = None
    if request.emission_control is not None:
        limit_so2, emission_prov = resolve_emission_limit(request.emission_control)
        emission_spec = (request.emission_control, limit_so2)
    ids = {p.batch_id for p in request.plan_a + request.plan_b}
    combustion_spec = combustion_prov = None
    if request.combustion_control is not None:
        vol_map = build_volatile_map(request.combustion_control, ids, None)
        comb_ctx, combustion_prov = resolve_combustion_context(request.combustion_control)
        combustion_spec = (request.combustion_control, vol_map, comb_ctx)
    batches = {b.id: b for b in db.query(StockIn).filter(StockIn.id.in_(ids)).all()}
    prices = max_std = tax_scope = delivery_scope = None
    if request.pricing is not None:
        prices = build_quote_map(request.pricing)
        tax_scope = request.pricing.tax_scope
        delivery_scope = request.pricing.delivery_scope
        if request.pricing.maximum_std_coal_cny_per_tonne is not None:
            max_std = Decimal(str(request.pricing.maximum_std_coal_cny_per_tonne))
    return api_response(
        data=_run_comparison(
            request,
            batches,
            None,
            prices,
            tax_scope,
            delivery_scope,
            max_std,
            emission_spec,
            emission_prov,
            combustion_spec,
            combustion_prov,
        )
    )


class LabComparison(Comparison):
    quality_basis: Literal["factory_assay"]
    links: Annotated[list[LabLink], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def exact_coverage(self):
        linked = {link.yard_batch_id for link in self.links}
        if len(linked) != len(self.links) or linked != {p.batch_id for p in self.plan_a + self.plan_b}:
            raise ValueError("每个使用的煤场批次须提供唯一的化验关联")
        return self


@router.post("/compare-lab")
def compare_lab(request: LabComparison, db: Session = Depends(get_db), _=Depends(get_current_user)):
    emission_spec = emission_prov = None
    if request.emission_control is not None:
        limit_so2, emission_prov = resolve_emission_limit(request.emission_control)
        emission_spec = (request.emission_control, limit_so2)
    assays = read_assays(request.links)
    used_ids = {p.batch_id for p in request.plan_a + request.plan_b}
    combustion_spec = combustion_prov = None
    if request.combustion_control is not None:
        vol_map = build_volatile_map(request.combustion_control, used_ids, assays)
        comb_ctx, combustion_prov = resolve_combustion_context(request.combustion_control)
        combustion_spec = (request.combustion_control, vol_map, comb_ctx)
    batches = {b.id: b for b in db.query(StockIn).filter(StockIn.id.in_(list(assays))).all()}
    prices = max_std = tax_scope = delivery_scope = None
    if request.pricing is not None:
        prices = build_quote_map(request.pricing)
        tax_scope = request.pricing.tax_scope
        delivery_scope = request.pricing.delivery_scope
        if request.pricing.maximum_std_coal_cny_per_tonne is not None:
            max_std = Decimal(str(request.pricing.maximum_std_coal_cny_per_tonne))
    payload = _run_comparison(
        request,
        batches,
        assays,
        prices,
        tax_scope,
        delivery_scope,
        max_std,
        emission_spec,
        emission_prov,
        combustion_spec,
        combustion_prov,
    )
    payload["source_instance"] = settings.QUALITY_SOURCE_INSTANCE
    payload["measurements"] = [
        dict(yard_batch_id=key, assay=record.model_dump(), sulfur_ar_pct=float(sulfur))
        for key, (record, sulfur) in assays.items()
    ]
    return api_response(data=payload)


class ProcurementCostComparison(BaseModel):
    unit: Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
    quality_basis: Literal["operator_confirmed_as_received", "factory_assay"]
    cost_basis: Literal["procurement_order_same_basis"]
    tax_scope: TaxScope
    delivery_scope: DeliveryScope
    minimum_kcal_kg: Annotated[float, Field(strict=True, gt=0, le=10000)]
    maximum_sulfur_pct: Annotated[float, Field(strict=True, ge=0, le=100)]
    maximum_std_coal_cny_per_tonne: UnitPriceCny | None = None
    plan_a: Annotated[list[Portion], Field(min_length=1, max_length=20)]
    plan_b: Annotated[list[Portion], Field(min_length=1, max_length=20)]
    order_links: Annotated[list[OrderCostLink], Field(min_length=1, max_length=20)]
    links: Annotated[list[LabLink], Field(min_length=1, max_length=20)] | None = None
    emission_control: EmissionControl | None = None
    combustion_control: CombustionControl | None = None

    @model_validator(mode="after")
    def validate_links_and_totals(self):
        totals = []
        for plan in (self.plan_a, self.plan_b):
            if len({p.batch_id for p in plan}) != len(plan):
                raise ValueError("同一方案不能重复选择一个批次")
            totals.append(sum(Decimal(str(p.tonnes)) for p in plan))
        if totals[0] != totals[1]:
            raise ValueError("两方案总吨数必须相等")
        used = {p.batch_id for p in self.plan_a + self.plan_b}
        order_ids = [item.yard_batch_id for item in self.order_links]
        if len(set(order_ids)) != len(order_ids) or set(order_ids) != used:
            raise ValueError("每个使用的煤场批次须提供唯一的采购订单关联")
        if self.quality_basis == "factory_assay":
            if not self.links:
                raise ValueError("入厂化验口径必须提供 links")
            lab_ids = [item.yard_batch_id for item in self.links]
            if len(set(lab_ids)) != len(lab_ids) or set(lab_ids) != used:
                raise ValueError("每个使用的煤场批次须提供唯一的化验关联")
        elif self.links is not None:
            raise ValueError("非化验关联口径不可提供 links")
        return self


@router.post("/compare-cost")
def compare_cost(
    request: ProcurementCostComparison,
    db: Session = Depends(get_db),
    _=Depends(get_current_user),
):
    emission_spec = emission_prov = None
    if request.emission_control is not None:
        limit_so2, emission_prov = resolve_emission_limit(request.emission_control)
        emission_spec = (request.emission_control, limit_so2)
    used_ids = {p.batch_id for p in request.plan_a + request.plan_b}
    batches = {b.id: b for b in db.query(StockIn).filter(StockIn.id.in_(used_ids)).all()}
    assays = read_assays(request.links) if request.quality_basis == "factory_assay" else None
    combustion_spec = combustion_prov = None
    if request.combustion_control is not None:
        vol_map = build_volatile_map(request.combustion_control, used_ids, assays)
        comb_ctx, combustion_prov = resolve_combustion_context(request.combustion_control)
        combustion_spec = (request.combustion_control, vol_map, comb_ctx)
    prices, order_quotes = read_procurement_prices(request.order_links, batches)
    max_std = (
        Decimal(str(request.maximum_std_coal_cny_per_tonne))
        if request.maximum_std_coal_cny_per_tonne is not None
        else None
    )
    payload = _run_comparison(
        request,
        batches,
        assays,
        prices,
        request.tax_scope,
        request.delivery_scope,
        max_std,
        emission_spec,
        emission_prov,
        combustion_spec,
        combustion_prov,
    )
    payload["procurement_source_instance"] = settings.PROCUREMENT_SOURCE_INSTANCE
    payload["order_quotes"] = order_quotes
    if assays is not None:
        payload["source_instance"] = settings.QUALITY_SOURCE_INSTANCE
        payload["measurements"] = [
            dict(yard_batch_id=key, assay=record.model_dump(), sulfur_ar_pct=float(sulfur))
            for key, (record, sulfur) in assays.items()
        ]
    return api_response(data=payload)
