"""同一结算口径下的配煤原煤成本、标准煤单价与采购订单价格核验。"""
import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Annotated, Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, BeforeValidator, Field, ValidationError

from app.config import settings

STD_COAL_KCAL_PER_KG = Decimal("7000")
KJ_PER_KCAL = Decimal("4.1868")
CENT = Decimal("0.01")
MILLI = Decimal("0.001")

Id = Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]
NonBlank = Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S")]
TaxScope = Literal["tax_included", "tax_excluded"]
DeliveryScope = Literal["arrival_plant", "departure_port"]


def checked_unit_price(value):
    if isinstance(value, bool):
        raise ValueError("单价不能是布尔值")
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    try:
        number = Decimal(str(value))
        if number.is_finite() and (
            number <= 0 or number > Decimal("100000") or number % CENT != 0
        ):
            raise ValueError("单价须大于0、不超过100000且最多两位小数")
    except InvalidOperation as exc:
        raise ValueError("单价格式无效") from exc
    return value


UnitPriceCny = Annotated[
    float,
    BeforeValidator(checked_unit_price),
    Field(gt=0, le=100_000, allow_inf_nan=False),
]


class BatchQuote(BaseModel):
    yard_batch_id: Id
    cny_per_tonne: UnitPriceCny
    price_evidence: NonBlank


class DeclaredPricing(BaseModel):
    cost_basis: Literal["operator_confirmed_same_basis"]
    tax_scope: TaxScope
    delivery_scope: DeliveryScope
    maximum_std_coal_cny_per_tonne: UnitPriceCny | None = None
    quotes: Annotated[list[BatchQuote], Field(min_length=1, max_length=100)]


class OrderCostLink(BaseModel):
    yard_batch_id: Id
    order_no: Annotated[str, Field(min_length=1, max_length=50, pattern=r"\S")]
    scope_evidence: NonBlank


class ProcurementOrderRecord(BaseModel):
    order_no: Annotated[str, Field(min_length=1, max_length=50, pattern=r"\S")]
    status: Annotated[str, Field(min_length=1, max_length=40, pattern=r"\S")]
    unit_price: UnitPriceCny
    contract_no: str | None = None
    supplier_name: str | None = None


def round_money(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def round_milli(value: Decimal) -> float:
    return float(value.quantize(MILLI, rounding=ROUND_HALF_UP))


def build_quote_map(pricing: DeclaredPricing) -> dict[int, Decimal]:
    return {item.yard_batch_id: Decimal(str(item.cny_per_tonne)) for item in pricing.quotes}


def read_procurement_prices(links: list[OrderCostLink], batches: dict) -> tuple[dict[int, Decimal], list[dict]]:
    base = (settings.FUEL_PROCUREMENT_URL or "").rstrip("/")
    secret = (settings.INTEGRATION_SECRET or "").strip()
    instance = (settings.PROCUREMENT_SOURCE_INSTANCE or "").strip()
    if not base or not secret or not instance:
        raise HTTPException(503, "请配置燃料采购服务、集成凭据及来源实例")

    for link in links:
        row = batches.get(link.yard_batch_id)
        if row is None:
            raise HTTPException(409, f"煤场批次 {link.yard_batch_id} 不存在")
        if row.order_no != link.order_no:
            raise HTTPException(409, "煤场批次采购订单号与声明不匹配")

    prices: dict[int, Decimal] = {}
    provenance: list[dict] = []
    cache: dict[str, ProcurementOrderRecord] = {}
    with httpx.Client(timeout=3.0, headers={"X-Integration-Token": secret}) as client:
        for link in links:
            if link.order_no not in cache:
                try:
                    response = client.get(
                        f"{base}/api/integration/order-info",
                        params={"order_no": link.order_no},
                    )
                except httpx.HTTPError as exc:
                    raise HTTPException(502, "燃料采购服务不可用或订单价格数据不完整") from exc
                if response.status_code == 404:
                    raise HTTPException(409, "无法定位对应采购订单")
                try:
                    response.raise_for_status()
                    payload = response.json()["data"]
                    record = ProcurementOrderRecord.model_validate(payload)
                except (httpx.HTTPError, KeyError, ValueError, TypeError, ValidationError) as exc:
                    raise HTTPException(502, "燃料采购服务不可用或订单价格数据不完整") from exc
                if record.order_no != link.order_no:
                    raise HTTPException(409, "采购订单编号与声明不匹配")
                if record.status == "CANCELLED":
                    raise HTTPException(409, "已取消采购订单不能作为成本依据")
                cache[link.order_no] = record
            order = cache[link.order_no]
            prices[link.yard_batch_id] = Decimal(str(order.unit_price))
            provenance.append(
                dict(
                    yard_batch_id=link.yard_batch_id,
                    order=order.model_dump(),
                    scope_evidence=link.scope_evidence,
                )
            )
    return prices, provenance


def summarize_plan_cost(
    total_tonnes: Decimal,
    total_heat_mcal: Decimal,
    total_cost_cny: Decimal,
) -> dict:
    std_tonnes = total_heat_mcal / STD_COAL_KCAL_PER_KG
    heat_gj = (total_heat_mcal * KJ_PER_KCAL) / Decimal("1000")
    return dict(
        total_cost_cny=round_money(total_cost_cny),
        raw_coal_cny_per_tonne=round_money(total_cost_cny / total_tonnes),
        standard_coal_tonnes=round_milli(std_tonnes),
        standard_coal_cny_per_tonne=round_money(total_cost_cny * STD_COAL_KCAL_PER_KG / total_heat_mcal),
        heat_gj=round_milli(heat_gj),
        heat_cost_cny_per_gj=round_money(total_cost_cny / heat_gj),
    )


def compare_exact_costs(
    exact_a: tuple[Decimal, Decimal, Decimal] | None,
    exact_b: tuple[Decimal, Decimal, Decimal] | None,
    tax_scope: TaxScope,
    delivery_scope: DeliveryScope,
) -> dict | None:
    if exact_a is None or exact_b is None:
        return None
    tonnes_a, heat_a, cost_a = exact_a
    tonnes_b, heat_b, cost_b = exact_b
    if cost_a < cost_b:
        cheaper_total = "plan_a"
    elif cost_b < cost_a:
        cheaper_total = "plan_b"
    else:
        cheaper_total = "equal"

    # Compare (cost_a / heat_a) vs (cost_b / heat_b) via exact cross-multiplication.
    lhs = cost_a * heat_b
    rhs = cost_b * heat_a
    if lhs < rhs:
        cheaper_std = "plan_a"
    elif rhs < lhs:
        cheaper_std = "plan_b"
    else:
        cheaper_std = "equal"

    std_price_a = cost_a * STD_COAL_KCAL_PER_KG / heat_a
    std_price_b = cost_b * STD_COAL_KCAL_PER_KG / heat_b
    gj_a = (heat_a * KJ_PER_KCAL) / Decimal("1000")
    gj_b = (heat_b * KJ_PER_KCAL) / Decimal("1000")
    return dict(
        currency="CNY",
        tax_scope=tax_scope,
        delivery_scope=delivery_scope,
        standard_coal_kcal_kg=7000,
        kj_per_kcal=4.1868,
        total_cost_diff_cny=round_money(cost_a - cost_b),
        raw_coal_diff_cny_per_tonne=round_money((cost_a / tonnes_a) - (cost_b / tonnes_b)),
        standard_coal_diff_cny_per_tonne=round_money(std_price_a - std_price_b),
        heat_cost_diff_cny_per_gj=round_money((cost_a / gj_a) - (cost_b / gj_b)),
        cheaper_total_cost_plan=cheaper_total,
        cheaper_standard_coal_plan=cheaper_std,
    )
