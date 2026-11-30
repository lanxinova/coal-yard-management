"""配煤方案烟气脱硫（FGD）出口 SO2 折算浓度校核与环保排放标准契约。"""
import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Annotated, Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, BeforeValidator, Field, ValidationError, model_validator

from app.config import settings

CENT = Decimal("0.01")


def _finite_decimal(value, label: str, low: Decimal, high: Decimal, step: Decimal, inclusive_low: bool = False):
    if isinstance(value, bool):
        raise ValueError(f"{label}不能是布尔值")
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    try:
        number = Decimal(str(value))
        too_low = number < low if inclusive_low else number <= low
        if number.is_finite() and (too_low or number > high or number % step != 0):
            raise ValueError(f"{label}超出允许范围或小数精度")
    except InvalidOperation as exc:
        raise ValueError(f"{label}格式无效") from exc
    return value


ConversionRate = Annotated[
    float,
    BeforeValidator(lambda v: _finite_decimal(v, "硫转化率", Decimal("0"), Decimal("1"), Decimal("0.0001"))),
    Field(gt=0, le=1, allow_inf_nan=False),
]
FgdEfficiencyPct = Annotated[
    float,
    BeforeValidator(lambda v: _finite_decimal(v, "脱硫效率", Decimal("0"), Decimal("99.99"), Decimal("0.01"), True)),
    Field(ge=0, le=99.99, allow_inf_nan=False),
]
FlueGasVolume = Annotated[
    float,
    BeforeValidator(lambda v: _finite_decimal(v, "单位干烟气量", Decimal("0"), Decimal("50"), Decimal("0.001"))),
    Field(gt=0, le=50, allow_inf_nan=False),
]
So2LimitMgNm3 = Annotated[
    float,
    BeforeValidator(lambda v: _finite_decimal(v, "SO2限值", Decimal("0"), Decimal("5000"), Decimal("0.01"))),
    Field(gt=0, le=5000, allow_inf_nan=False),
]


class EmissionControl(BaseModel):
    limit_basis: Literal["operator_declared_limit", "emission_service_standard"]
    reference_o2_pct: Literal[6.0] = 6.0
    so2_conversion_rate: ConversionRate
    fgd_efficiency_pct: FgdEfficiencyPct
    dry_flue_gas_nm3_per_kg: FlueGasVolume
    limit_so2_mg_nm3: So2LimitMgNm3 | None = None
    standard_code: Annotated[str, Field(min_length=1, max_length=50, pattern=r"\S")] | None = None
    assumption_evidence: Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S")]

    @model_validator(mode="after")
    def check_limit_source(self):
        if self.limit_basis == "operator_declared_limit":
            if self.limit_so2_mg_nm3 is None or self.standard_code is not None:
                raise ValueError("人工声明限值模式须提供 limit_so2_mg_nm3 且不可提供 standard_code")
        else:
            if self.standard_code is None or self.limit_so2_mg_nm3 is not None:
                raise ValueError("环保标准关联模式须提供 standard_code 且不可提供 limit_so2_mg_nm3")
        return self


class EmissionStandardRecord(BaseModel):
    id: Annotated[int, Field(strict=True, gt=0)]
    code: Annotated[str, Field(min_length=1, max_length=50, pattern=r"\S")]
    name: Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
    standard_type: Annotated[str, Field(min_length=1, max_length=40, pattern=r"\S")]
    limit_so2: So2LimitMgNm3
    reference_o2: float
    is_active: Literal[True]


def _round2(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def resolve_emission_limit(control: EmissionControl) -> tuple[Decimal, dict | None]:
    if control.limit_basis == "operator_declared_limit":
        return Decimal(str(control.limit_so2_mg_nm3)), None

    base = (settings.EMISSION_MONITORING_URL or "").rstrip("/")
    token = (settings.EMISSION_READ_TOKEN or "").strip()
    instance = (settings.EMISSION_SOURCE_INSTANCE or "").strip()
    if not base or not token or not instance:
        raise HTTPException(503, "请配置环保监测服务、只读凭据及来源实例")

    try:
        with httpx.Client(timeout=3.0, headers={"Authorization": "Bearer " + token}) as client:
            resp = client.get(f"{base}/api/standards", params={"is_active": "true"})
            resp.raise_for_status()
            items = resp.json()["data"]
            if not isinstance(items, list):
                raise ValueError("standards list expected")
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, "环保监测服务不可用或标准数据不完整") from exc

    matched = [item for item in items if isinstance(item, dict) and item.get("code") == control.standard_code]
    if len(matched) != 1:
        raise HTTPException(409, "无法定位唯一启用的排放标准")
    try:
        record = EmissionStandardRecord.model_validate(matched[0])
    except ValidationError as exc:
        raise HTTPException(502, "环保监测服务不可用或标准数据不完整") from exc

    try:
        ref_o2 = Decimal(str(record.reference_o2))
    except InvalidOperation as exc:
        raise HTTPException(502, "环保标准基准氧格式无效") from exc
    if ref_o2 != Decimal("6"):
        raise HTTPException(409, "燃煤配煤排放校核仅适用 6% 基准氧排放标准")

    return Decimal(str(record.limit_so2)), {
        "emission_source_instance": instance,
        "standard": record.model_dump(),
    }


def summarize_plan_emission(
    total_tonnes: Decimal,
    sulfur_sum: Decimal,
    control: EmissionControl,
    limit_so2: Decimal,
) -> tuple[dict, bool]:
    conv = Decimal(str(control.so2_conversion_rate))
    fgd = Decimal(str(control.fgd_efficiency_pct))
    flue = Decimal(str(control.dry_flue_gas_nm3_per_kg))

    denom = total_tonnes * flue
    raw_num = Decimal("20000") * sulfur_sum * conv
    emit_num = Decimal("200") * sulfur_sum * conv * (Decimal("100") - fgd)
    exceeds = emit_num > limit_so2 * denom

    unabated = raw_num / denom
    emitted = emit_num / denom
    margin = limit_so2 - emitted
    return (
        dict(
            reference_o2_pct=6.0,
            unabated_so2_mg_nm3=_round2(unabated),
            emitted_so2_mg_nm3=_round2(emitted),
            limit_so2_mg_nm3=_round2(limit_so2),
            margin_mg_nm3=_round2(margin),
        ),
        exceeds,
    )
