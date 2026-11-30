"""同一批次库存快照下的只读配煤情景比较。"""
from decimal import Decimal
from typing import Annotated, Literal
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.services.blend_lab import LabLink, read_assays
from app.config import settings
from app.models.stock_in import StockIn
from app.schemas.quantity import MovementQuantity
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

    @model_validator(mode="after")
    def comparable(self):
        totals = []
        for plan in (self.plan_a, self.plan_b):
            if len({p.batch_id for p in plan}) != len(plan):
                raise ValueError("同一方案不能重复选择一个批次")
            totals.append(sum(Decimal(str(p.tonnes)) for p in plan))
        if totals[0] != totals[1]:
            raise ValueError("两方案总吨数必须相等")
        return self


def evaluate(plan, batches, limits, assays=None):
    issues = []
    heat = sulfur = Decimal(0)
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
        if not (heat_value is not None and 0 < heat_value <= 10000
                and sulfur_value is not None and 0 <= sulfur_value <= 100):
            issues.append(f"批次 {row.stockin_no} 缺少有效热值或硫分")
            complete = False
            continue
        heat += mass * Decimal(str(heat_value))
        sulfur += mass * Decimal(str(sulfur_value))
    if complete:
        if heat < Decimal(str(limits.minimum_kcal_kg)) * total:
            issues.append("低于最低热值")
        if sulfur > Decimal(str(limits.maximum_sulfur_pct)) * total:
            issues.append("超过硫分上限")
    return dict(feasible=not issues, reasons=issues, tonnes=float(total),
                kcal_kg=float(heat / total) if complete else None,
                sulfur_pct=float(sulfur / total) if complete else None)


@router.post("/compare")
def compare(request: Comparison, db: Session = Depends(get_db), _=Depends(get_current_user)):
    ids = {p.batch_id for p in request.plan_a + request.plan_b}
    batches = {b.id: b for b in db.query(StockIn).filter(StockIn.id.in_(ids)).all()}
    return api_response(data=dict(scenario=request.model_dump(),
                                  plan_a=evaluate(request.plan_a, batches, request),
                                  plan_b=evaluate(request.plan_b, batches, request)))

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
    assays = read_assays(request.links)
    batches = {b.id: b for b in db.query(StockIn).filter(StockIn.id.in_(list(assays))).all()}
    return api_response(data=dict(
        scenario=request.model_dump(), source_instance=settings.QUALITY_SOURCE_INSTANCE,
        measurements=[dict(yard_batch_id=key, assay=record.model_dump(), sulfur_ar_pct=float(sulfur))
                      for key, (record, sulfur) in assays.items()],
        plan_a=evaluate(request.plan_a, batches, request, assays),
        plan_b=evaluate(request.plan_b, batches, request, assays)))
