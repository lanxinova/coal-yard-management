"""同一批次库存快照下的只读配煤情景比较。"""
from decimal import Decimal
from typing import Annotated, Literal
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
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


def evaluate(plan, batches, limits):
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
        if not (row.calorific_value is not None and 0 < row.calorific_value <= 10000
                and row.sulfur is not None and 0 <= row.sulfur <= 100):
            issues.append(f"批次 {row.stockin_no} 缺少有效热值或硫分")
            complete = False
            continue
        heat += mass * Decimal(str(row.calorific_value))
        sulfur += mass * Decimal(str(row.sulfur))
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
