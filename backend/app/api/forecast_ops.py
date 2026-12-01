"""煤场滚动库存预测与引用既有出入库单的现场作业记录 API。"""
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_write
from app.models.stock_in import StockIn
from app.models.stock_out import StockOut, StockOutStatus
from app.models.user import User
from app.models.yard import CoalYard
from app.models.yard_operation import YardOperationLog
from app.schemas.quantity import MovementQuantity
from app.services.forecast import ForecastRequest, fmt_tonnes, run_inventory_forecast
from app.services.inventory_quantity import stored_quantity
from app.utils.helpers import api_response, paginate_response

router = APIRouter(tags=["库存预测与煤场作业"])

OperationType = Literal["STACKING", "RECLAIMING", "PILE_TURNING", "COMPACTION"]


class OperationLogCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    request_id: UUID
    operation_type: OperationType
    yard_id: Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]
    stockin_id: Optional[Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]] = None
    stockout_id: Optional[Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]] = None
    tonnes_handled: MovementQuantity
    operated_at: datetime
    equipment_label: Optional[Annotated[str, Field(min_length=1, max_length=80)]] = None
    notes: Optional[Annotated[str, Field(min_length=1, max_length=300)]] = None

    @model_validator(mode="after")
    def check_document_reference_rules(self) -> "OperationLogCreate":
        if self.operation_type in ("STACKING", "PILE_TURNING", "COMPACTION"):
            if self.stockin_id is None or self.stockout_id is not None:
                raise ValueError(f"{self.operation_type} 作业必须且仅能关联既有入场单(stockin_id)")
        elif self.operation_type == "RECLAIMING":
            if self.stockout_id is None:
                raise ValueError("RECLAIMING 取煤作业必须关联既有出场单(stockout_id)")
        return self


def _serialize_operation(
    row: YardOperationLog,
    stockin: Optional[StockIn] = None,
    stockout: Optional[StockOut] = None,
    yard_remaining: Optional[Decimal] = None,
    replayed: bool = False,
) -> dict:
    payload = {
        "id": row.id,
        "operation_no": row.operation_no,
        "operation_type": row.operation_type,
        "yard_id": row.yard_id,
        "stockin_id": row.stockin_id,
        "referenced_stockin_no": stockin.stockin_no if stockin else None,
        "stockout_id": row.stockout_id,
        "referenced_stockout_no": stockout.stockout_no if stockout else None,
        "coal_type": row.coal_type,
        "tonnes_handled": row.tonnes_handled,
        "inventory_impact": "NONE_REFERENCE_ONLY",
        "equipment_label": row.equipment_label,
        "operator": row.operator,
        "operated_at": row.operated_at.isoformat(),
        "notes": row.notes,
        "replayed": replayed,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if yard_remaining is not None:
        payload["yard_remaining_tonnes"] = fmt_tonnes(yard_remaining)
    return payload


def _yard_remaining_decimal(db: Session, yard_id: int) -> Decimal:
    rows = db.query(StockIn.remaining_quantity).filter(StockIn.yard_id == yard_id, StockIn.remaining_quantity > 0).all()
    return sum((stored_quantity(r[0]) for r in rows), Decimal("0.000"))


@router.post("/api/forecast/simulate")
def simulate_inventory_forecast(
    payload: ForecastRequest,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    batches = db.query(StockIn).filter(StockIn.remaining_quantity > 0).all()
    data = run_inventory_forecast(batches, payload)
    return api_response(message="滚动库存预测已生成（只读模拟，未改动账面库存）", data=data)


@router.get("/api/operations")
def list_operation_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    yard_id: Optional[int] = None,
    stockin_id: Optional[int] = None,
    stockout_id: Optional[int] = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = db.query(YardOperationLog)
    if yard_id is not None:
        q = q.filter(YardOperationLog.yard_id == yard_id)
    if stockin_id is not None:
        q = q.filter(YardOperationLog.stockin_id == stockin_id)
    if stockout_id is not None:
        q = q.filter(YardOperationLog.stockout_id == stockout_id)

    total = q.count()
    rows = (
        q.order_by(YardOperationLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    in_ids = {r.stockin_id for r in rows if r.stockin_id}
    out_ids = {r.stockout_id for r in rows if r.stockout_id}
    ins_map = {s.id: s for s in db.query(StockIn).filter(StockIn.id.in_(in_ids)).all()} if in_ids else {}
    outs_map = {o.id: o for o in db.query(StockOut).filter(StockOut.id.in_(out_ids)).all()} if out_ids else {}
    items = [
        _serialize_operation(r, ins_map.get(r.stockin_id), outs_map.get(r.stockout_id))
        for r in rows
    ]
    return api_response(data=paginate_response(items, total, page, page_size))


@router.post("/api/operations")
def create_operation_log(
    payload: OperationLogCreate,
    db: Session = Depends(get_db),
    current: User = Depends(require_write),
):
    """登记煤场作业记录：强制引用既有入场/出场单据并校验批次归属，严禁二次扣减或增加账面库存。"""
    yard = db.get(CoalYard, payload.yard_id)
    if yard is None:
        raise HTTPException(404, "堆区不存在")

    handled = Decimal(str(payload.tonnes_handled)).quantize(Decimal("0.001"))
    op_no = f"OP-{payload.request_id}"

    fingerprint_spec = {
        "operation_type": payload.operation_type,
        "yard_id": payload.yard_id,
        "stockin_id": payload.stockin_id,
        "stockout_id": payload.stockout_id,
        "tonnes_handled": fmt_tonnes(handled),
        "operated_at": payload.operated_at.isoformat(),
        "equipment_label": payload.equipment_label,
        "notes": payload.notes,
        "operator": current.username,
    }
    fingerprint = sha256(
        json.dumps(fingerprint_spec, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()

    existing = db.query(YardOperationLog).filter_by(operation_no=op_no).first()
    if existing is not None:
        if existing.payload_hash != fingerprint:
            raise HTTPException(409, "作业请求编号已用于不同参数的煤场作业记录")
        in_doc = db.get(StockIn, existing.stockin_id) if existing.stockin_id else None
        out_doc = db.get(StockOut, existing.stockout_id) if existing.stockout_id else None
        yard_rem = _yard_remaining_decimal(db, payload.yard_id)
        return api_response(
            message="作业记录已存在（幂等返回，未二次扣账）",
            data=_serialize_operation(existing, in_doc, out_doc, yard_rem, replayed=True),
        )

    stockin: Optional[StockIn] = None
    stockout: Optional[StockOut] = None

    if payload.stockin_id is not None:
        stockin = db.get(StockIn, payload.stockin_id)
        if stockin is None:
            raise HTTPException(404, "引用的入场单不存在")
        if stockin.yard_id != payload.yard_id:
            raise HTTPException(409, "引用的入场单不属于该堆区")

    if payload.stockout_id is not None:
        stockout = db.get(StockOut, payload.stockout_id)
        if stockout is None:
            raise HTTPException(404, "引用的出场单不存在")
        if stockout.yard_id != payload.yard_id:
            raise HTTPException(409, "引用的出场单不属于该堆区")
        if stockout.status not in (StockOutStatus.COMPLETED, StockOutStatus.APPROVED):
            raise HTTPException(409, "仅已完成或审批通过的出场单可关联取煤作业记录")
        out_qty = stored_quantity(stockout.quantity)
        if handled > out_qty:
            raise HTTPException(409, "取煤作业吨数不能超过所引用出场单的已核准出场吨数")
        if stockin is not None:
            try:
                breakdown = json.loads(stockout.fifo_breakdown or "[]")
            except ValueError as exc:
                raise HTTPException(409, "出场单 FIFO 明细损坏，无法核对批次关联") from exc
            matched_item = next(
                (item for item in breakdown if item.get("stockin_no") == stockin.stockin_no),
                None,
            )
            if matched_item is None:
                raise HTTPException(409, "引用的入场批次不在该出场单 FIFO 扣减明细中")
            taken_qty = stored_quantity(matched_item.get("taken"))
            if handled > taken_qty:
                raise HTTPException(409, "取煤作业吨数超过该批次在此出场单中的扣减量")
        coal_type = stockout.coal_type
    else:
        assert stockin is not None
        if payload.operation_type == "STACKING":
            max_qty = stored_quantity(stockin.quantity)
            if handled > max_qty:
                raise HTTPException(409, "归垛作业吨数不能超过所引用入场单的入场吨数")
        else:
            rem_qty = stored_quantity(stockin.remaining_quantity)
            if handled > rem_qty:
                raise HTTPException(409, "翻堆或压实作业吨数不能超过该入场批次当前剩余库存")
        coal_type = stockin.coal_type

    entry = YardOperationLog(
        operation_no=op_no,
        operation_type=payload.operation_type,
        yard_id=payload.yard_id,
        stockin_id=payload.stockin_id,
        stockout_id=payload.stockout_id,
        coal_type=coal_type,
        tonnes_handled=fmt_tonnes(handled),
        equipment_label=payload.equipment_label,
        operator=current.username,
        operated_at=payload.operated_at,
        notes=payload.notes,
        payload_hash=fingerprint,
    )
    db.add(entry)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(YardOperationLog).filter_by(operation_no=op_no).first()
        if existing is None:
            raise
        if existing.payload_hash != fingerprint:
            raise HTTPException(409, "作业请求编号已用于不同参数的煤场作业记录")
        yard_rem = _yard_remaining_decimal(db, payload.yard_id)
        return api_response(
            message="作业记录已存在（幂等返回，未二次扣账）",
            data=_serialize_operation(existing, stockin, stockout, yard_rem, replayed=True),
        )

    db.refresh(entry)
    yard_rem = _yard_remaining_decimal(db, payload.yard_id)
    return api_response(
        message="煤场作业记录已登记（仅引用既有出入库单，未二次扣减库存）",
        data=_serialize_operation(entry, stockin, stockout, yard_rem, replayed=False),
    )
