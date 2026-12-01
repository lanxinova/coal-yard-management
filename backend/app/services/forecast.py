"""煤场滚动库存预测服务：按期初批次库存、模拟到货与耗用生成预测，显式标注假设与缺数。"""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.stock_in import StockIn
from app.schemas.quantity import InventoryQuantity, MovementQuantity
from app.services.inventory_quantity import stored_quantity

MILLI = Decimal("0.001")


def fmt_tonnes(value: Decimal) -> str:
    return f"{value.quantize(MILLI):f}"


class SimulatedArrival(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    arrival_date: date
    coal_type: Annotated[str, Field(min_length=1, max_length=50)]
    tonnes: MovementQuantity
    source_note: Annotated[str, Field(min_length=1, max_length=120)]


class SimulatedConsumption(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    consume_date: date
    tonnes: InventoryQuantity
    basis_note: Optional[Annotated[str, Field(min_length=1, max_length=120)]] = None


class ForecastRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    start_date: date
    horizon_days: Annotated[int, Field(strict=True, ge=1, le=90)]
    coal_type: Optional[Annotated[str, Field(min_length=1, max_length=50)]] = None
    default_daily_consumption_tonnes: Optional[InventoryQuantity] = None
    safety_floor_tonnes: InventoryQuantity = 0
    simulated_arrivals: list[SimulatedArrival] = Field(default_factory=list, max_length=180)
    daily_consumption: list[SimulatedConsumption] = Field(default_factory=list, max_length=90)

    @field_validator("daily_consumption")
    @classmethod
    def unique_consume_dates(cls, items: list[SimulatedConsumption]) -> list[SimulatedConsumption]:
        if len({item.consume_date for item in items}) != len(items):
            raise ValueError("同一日期不能重复登记耗煤计划")
        return items

    @model_validator(mode="after")
    def check_dates_in_horizon(self) -> "ForecastRequest":
        end_date = self.start_date + timedelta(days=self.horizon_days - 1)
        for item in self.daily_consumption:
            if not (self.start_date <= item.consume_date <= end_date):
                raise ValueError(f"耗煤日期 {item.consume_date} 超出预测区间 [{self.start_date}, {end_date}]")
        return self


def run_inventory_forecast(batches: list[StockIn], req: ForecastRequest) -> dict:
    end_date = req.start_date + timedelta(days=req.horizon_days - 1)
    assumptions: list[str] = [
        "只读模拟：仅基于当前账面剩余库存与输入计划推演，不修改任何入场/出场账面余额，不接入DCS实时给煤量。",
        "同煤种多批次库存按千分吨 Decimal 精确汇总，并按入场时间先后维护批次明细。",
    ]
    missing_data: list[dict] = []

    filtered_batches = [
        b for b in batches if req.coal_type is None or b.coal_type == req.coal_type
    ]
    filtered_batches.sort(key=lambda b: (b.stocked_at, b.id))

    opening_total = Decimal("0.000")
    by_coal_type: dict[str, dict] = {}
    for batch in filtered_batches:
        qty = stored_quantity(batch.remaining_quantity)
        if qty <= 0:
            continue
        opening_total += qty
        group = by_coal_type.setdefault(
            batch.coal_type,
            {
                "coal_type": batch.coal_type,
                "batch_count": 0,
                "opening_tonnes": Decimal("0.000"),
                "batches": [],
            },
        )
        group["batch_count"] += 1
        group["opening_tonnes"] += qty
        group["batches"].append(
            {
                "batch_id": batch.id,
                "stockin_no": batch.stockin_no,
                "yard_id": batch.yard_id,
                "stocked_at": batch.stocked_at.isoformat(),
                "remaining_tonnes": fmt_tonnes(qty),
                "calorific_value": batch.calorific_value,
            }
        )
        missing_fields = []
        if batch.calorific_value is None:
            missing_fields.append("calorific_value")
        if batch.sulfur is None:
            missing_fields.append("sulfur")
        if missing_fields:
            missing_data.append(
                {
                    "kind": "batch_quality_missing",
                    "stockin_no": batch.stockin_no,
                    "coal_type": batch.coal_type,
                    "missing_fields": missing_fields,
                }
            )

    if opening_total == 0:
        missing_data.append(
            {
                "kind": "opening_inventory_zero",
                "detail": "当前筛选条件下期初可用批次库存为 0.000 吨",
            }
        )

    # 汇总窗口内外的模拟到货
    arrivals_by_date: dict[date, Decimal] = {}
    ignored_arrivals_out_of_window = 0
    ignored_arrivals_other_coal = 0
    for arr in req.simulated_arrivals:
        if req.coal_type is not None and arr.coal_type != req.coal_type:
            ignored_arrivals_other_coal += 1
            continue
        if not (req.start_date <= arr.arrival_date <= end_date):
            ignored_arrivals_out_of_window += 1
            continue
        qty = Decimal(str(arr.tonnes)).quantize(MILLI)
        arrivals_by_date[arr.arrival_date] = arrivals_by_date.get(arr.arrival_date, Decimal("0.000")) + qty

    if ignored_arrivals_other_coal:
        assumptions.append(f"已忽略 {ignored_arrivals_other_coal} 条非目标煤种({req.coal_type})的模拟到货。")
    if ignored_arrivals_out_of_window:
        assumptions.append(f"已忽略 {ignored_arrivals_out_of_window} 条预测日期区间外的模拟到货。")

    explicit_consumption = {
        c.consume_date: Decimal(str(c.tonnes)).quantize(MILLI) for c in req.daily_consumption
    }
    default_daily = (
        Decimal(str(req.default_daily_consumption_tonnes)).quantize(MILLI)
        if req.default_daily_consumption_tonnes is not None
        else None
    )
    if default_daily is not None:
        assumptions.append(f"未单独指定日耗的日期按默认日耗 {fmt_tonnes(default_daily)} 吨推演。")

    safety_floor = Decimal(str(req.safety_floor_tonnes)).quantize(MILLI)
    unspecified_dates: list[str] = []
    daily_series: list[dict] = []

    current_stock = opening_total
    total_arrivals = Decimal("0.000")
    total_planned_consumption = Decimal("0.000")
    total_actual_consumption = Decimal("0.000")
    total_shortfall = Decimal("0.000")
    first_stockout_date: Optional[str] = None
    first_below_safety_date: Optional[str] = None

    for offset in range(req.horizon_days):
        cur_date = req.start_date + timedelta(days=offset)
        day_opening = current_stock
        day_arrival = arrivals_by_date.get(cur_date, Decimal("0.000"))
        if cur_date in explicit_consumption:
            planned = explicit_consumption[cur_date]
            consumption_source = "explicit"
        elif default_daily is not None:
            planned = default_daily
            consumption_source = "default_assumption"
        else:
            planned = Decimal("0.000")
            consumption_source = "missing_assumed_zero"
            unspecified_dates.append(cur_date.isoformat())

        available = day_opening + day_arrival
        if available >= planned:
            actual = planned
            shortfall = Decimal("0.000")
            closing = available - planned
            stockout = False
        else:
            actual = available
            shortfall = planned - available
            closing = Decimal("0.000")
            stockout = True
            if first_stockout_date is None:
                first_stockout_date = cur_date.isoformat()

        below_safety = closing < safety_floor
        if below_safety and first_below_safety_date is None:
            first_below_safety_date = cur_date.isoformat()

        total_arrivals += day_arrival
        total_planned_consumption += planned
        total_actual_consumption += actual
        total_shortfall += shortfall
        current_stock = closing

        daily_series.append(
            {
                "date": cur_date.isoformat(),
                "opening_tonnes": fmt_tonnes(day_opening),
                "arrival_tonnes": fmt_tonnes(day_arrival),
                "planned_consumption_tonnes": fmt_tonnes(planned),
                "actual_consumption_tonnes": fmt_tonnes(actual),
                "shortfall_tonnes": fmt_tonnes(shortfall),
                "closing_tonnes": fmt_tonnes(closing),
                "consumption_source": consumption_source,
                "stockout": stockout,
                "below_safety_floor": below_safety,
            }
        )

    if unspecified_dates:
        missing_data.append(
            {
                "kind": "daily_consumption_missing",
                "dates": unspecified_dates,
                "detail": "上述日期未提供日耗计划且未设默认日耗，按 0.000 吨保守占位。",
            }
        )
        assumptions.append(f"{len(unspecified_dates)} 个未提供日耗计划的日期按 0.000 吨占位计算。")

    if total_planned_consumption == 0:
        supply_status = "ZERO_CONSUMPTION"
        estimated_days = None
        assumptions.append("模拟期总计划耗煤量为 0.000 吨（停炉备用或零消耗情景），静态可用天数不适用(null)。")
    else:
        avg_daily = total_planned_consumption / Decimal(req.horizon_days)
        estimated_days = float((opening_total / avg_daily).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        supply_status = "STOCKOUT_RISK" if first_stockout_date is not None else "SUFFICIENT"

    coal_type_breakdown = [
        {
            "coal_type": grp["coal_type"],
            "batch_count": grp["batch_count"],
            "opening_tonnes": fmt_tonnes(grp["opening_tonnes"]),
            "batches": grp["batches"],
        }
        for grp in sorted(by_coal_type.values(), key=lambda g: g["coal_type"])
    ]

    return {
        "scope": "simulation_readonly",
        "start_date": req.start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "horizon_days": req.horizon_days,
        "coal_type_filter": req.coal_type,
        "opening_tonnes": fmt_tonnes(opening_total),
        "total_simulated_arrival_tonnes": fmt_tonnes(total_arrivals),
        "total_planned_consumption_tonnes": fmt_tonnes(total_planned_consumption),
        "total_actual_consumption_tonnes": fmt_tonnes(total_actual_consumption),
        "total_shortfall_tonnes": fmt_tonnes(total_shortfall),
        "ending_tonnes": fmt_tonnes(current_stock),
        "supply_status": supply_status,
        "estimated_opening_days_of_supply": estimated_days,
        "first_stockout_date": first_stockout_date,
        "first_below_safety_floor_date": first_below_safety_date,
        "coal_type_opening_breakdown": coal_type_breakdown,
        "assumptions": assumptions,
        "missing_data": missing_data,
        "daily_series": daily_series,
    }
