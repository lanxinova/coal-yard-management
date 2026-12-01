"""配煤方案稳燃挥发分（Vdaf）下限与锅炉运行氧量 / SCR 出口 NOx 排放耦合校核。"""
import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Annotated, Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, BeforeValidator, Field, ValidationError, model_validator

from app.config import settings

CENT = Decimal("0.01")
Id = Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]
NonBlank = Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S")]


def _finite_dec(value, label: str, low: Decimal, high: Decimal, step: Decimal, inclusive_low: bool = False):
    if isinstance(value, bool):
        raise ValueError(f"{label}不能是布尔值")
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    try:
        num = Decimal(str(value))
        too_low = num < low if inclusive_low else num <= low
        if num.is_finite() and (too_low or num > high or num % step != 0):
            raise ValueError(f"{label}超出允许范围或小数精度")
    except InvalidOperation as exc:
        raise ValueError(f"{label}格式无效") from exc
    return value


VdafPct = Annotated[
    float,
    BeforeValidator(lambda v: _finite_dec(v, "干燥无灰基挥发分Vdaf", Decimal("0"), Decimal("80"), Decimal("0.01"))),
    Field(gt=0, le=80, allow_inf_nan=False),
]
LoadMw = Annotated[
    float,
    BeforeValidator(lambda v: _finite_dec(v, "机组负荷", Decimal("0"), Decimal("2000"), Decimal("0.01"))),
    Field(gt=0, le=2000, allow_inf_nan=False),
]
FlueO2Pct = Annotated[
    float,
    BeforeValidator(lambda v: _finite_dec(v, "运行氧量", Decimal("0.5"), Decimal("15"), Decimal("0.01"), True)),
    Field(ge=0.5, le=15, allow_inf_nan=False),
]
ScrEfficiencyPct = Annotated[
    float,
    BeforeValidator(lambda v: _finite_dec(v, "SCR脱硝效率", Decimal("0"), Decimal("99.99"), Decimal("0.01"), True)),
    Field(ge=0, le=99.99, allow_inf_nan=False),
]
NoxMgNm3 = Annotated[
    float,
    BeforeValidator(lambda v: _finite_dec(v, "NOx浓度或限值", Decimal("0"), Decimal("3000"), Decimal("0.01"))),
    Field(gt=0, le=3000, allow_inf_nan=False),
]
Sensitivity = Annotated[
    float,
    BeforeValidator(lambda v: _finite_dec(v, "NOx耦合灵敏度", Decimal("0"), Decimal("500"), Decimal("0.01"), True)),
    Field(ge=0, le=500, allow_inf_nan=False),
]


class BatchVolatileQuote(BaseModel):
    yard_batch_id: Id
    vdaf_pct: VdafPct
    volatile_evidence: NonBlank


class CombustionControl(BaseModel):
    volatile_basis: Literal["operator_declared_vdaf", "factory_assay_vdaf"]
    window_basis: Literal["operator_declared_window", "efficiency_service_window"]
    nox_limit_basis: Literal["operator_declared_limit", "emission_service_standard"]
    reference_o2_pct: Literal[6.0] = 6.0

    # 机组工况与氧量窗口
    efficiency_unit_code: Annotated[str, Field(min_length=1, max_length=16, pattern=r"\S")] | None = None
    load_mw: LoadMw
    capacity_mw: LoadMw | None = None
    planned_flue_o2_pct: FlueO2Pct | None = None
    minimum_vdaf_pct: VdafPct | None = None

    # 氧量—挥发分—SCR 脱硝耦合参数
    base_raw_nox_mg_nm3: NoxMgNm3 = 260.0
    o2_nox_sensitivity_mg_per_pct: Sensitivity = 42.0
    low_volatile_nox_sensitivity: Sensitivity = 6.5
    scr_efficiency_pct: ScrEfficiencyPct = 85.0
    limit_nox_mg_nm3: NoxMgNm3 | None = None
    nox_standard_code: Annotated[str, Field(min_length=1, max_length=50, pattern=r"\S")] | None = None

    volatile_quotes: list[BatchVolatileQuote] | None = None
    assumption_evidence: NonBlank

    @model_validator(mode="after")
    def validate_modes(self) -> "CombustionControl":
        if self.volatile_basis == "operator_declared_vdaf":
            if not self.volatile_quotes:
                raise ValueError("人工声明挥发分模式须提供 volatile_quotes")
        elif self.volatile_quotes is not None:
            raise ValueError("化验挥发分折算模式不可同时提供 volatile_quotes")

        if self.window_basis == "operator_declared_window":
            if self.capacity_mw is None or self.planned_flue_o2_pct is None or self.minimum_vdaf_pct is None:
                raise ValueError("人工声明燃烧窗口须提供 capacity_mw、planned_flue_o2_pct 与 minimum_vdaf_pct")
            if self.efficiency_unit_code is not None:
                raise ValueError("人工声明燃烧窗口不可提供 efficiency_unit_code")
            if self.load_mw > self.capacity_mw:
                raise ValueError("机组负荷不能超过额定容量")
        else:
            if self.efficiency_unit_code is None or self.capacity_mw is not None:
                raise ValueError("能效服务窗口模式须提供 efficiency_unit_code 且不可手工指定 capacity_mw")

        if self.nox_limit_basis == "operator_declared_limit":
            if self.limit_nox_mg_nm3 is None or self.nox_standard_code is not None:
                raise ValueError("人工声明 NOx 限值模式须提供 limit_nox_mg_nm3 且不可提供 nox_standard_code")
        else:
            if self.nox_standard_code is None or self.limit_nox_mg_nm3 is not None:
                raise ValueError("环保标准 NOx 模式须提供 nox_standard_code 且不可提供 limit_nox_mg_nm3")
        return self


class UpstreamCombustionWindow(BaseModel):
    contract_version: Literal["unit-combustion-window/v1"]
    source_system: Literal["coal-unit-efficiency"]
    unit_code: Annotated[str, Field(min_length=1, max_length=16)]
    capacity_mw: LoadMw
    load_mw: LoadMw
    load_ratio: float
    load_regime: Literal["DEEP_PEAK_SHAVING", "PARTIAL_LOAD", "HIGH_LOAD"]
    recommended_o2_pct: FlueO2Pct
    o2_operating_band_pct: Annotated[list[float], Field(min_length=2, max_length=2)]
    min_safe_vdaf_pct: VdafPct
    recommended_mill_combo: str


class NoxStandardRecord(BaseModel):
    id: Annotated[int, Field(strict=True, gt=0)]
    code: Annotated[str, Field(min_length=1, max_length=50, pattern=r"\S")]
    name: Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
    standard_type: Annotated[str, Field(min_length=1, max_length=40, pattern=r"\S")]
    limit_nox: NoxMgNm3
    reference_o2: float
    is_active: Literal[True]


def _round2(val: Decimal) -> float:
    return float(val.quantize(CENT, rounding=ROUND_HALF_UP))


def resolve_combustion_context(control: CombustionControl) -> tuple[dict, dict | None]:
    provenance: dict = {}

    if control.window_basis == "operator_declared_window":
        cap = Decimal(str(control.capacity_mw))
        load = Decimal(str(control.load_mw))
        ratio = load / cap
        regime = (
            "DEEP_PEAK_SHAVING"
            if ratio < Decimal("0.50")
            else ("PARTIAL_LOAD" if ratio < Decimal("0.75") else "HIGH_LOAD")
        )
        planned_o2 = Decimal(str(control.planned_flue_o2_pct))
        min_vdaf = Decimal(str(control.minimum_vdaf_pct))
        o2_band = None
        recommended_o2 = planned_o2
    else:
        base = (settings.EFFICIENCY_SYSTEM_URL or "").rstrip("/")
        token = (settings.EFFICIENCY_READ_TOKEN or "").strip()
        instance = (settings.EFFICIENCY_SOURCE_INSTANCE or "").strip()
        if not base or not token or not instance:
            raise HTTPException(503, "请配置燃煤能效服务、只读凭据及来源实例")
        try:
            with httpx.Client(timeout=3.0, headers={"Authorization": "Bearer " + token}) as client:
                resp = client.get(
                    f"{base}/api/integration/unit-combustion-window/{control.efficiency_unit_code}",
                    params={"load_mw": control.load_mw},
                )
                if resp.status_code == 404:
                    raise HTTPException(409, "能效服务中未找到指定运行机组")
                if resp.status_code == 422:
                    raise HTTPException(409, "请求负荷超出目标机组有效容量范围")
                resp.raise_for_status()
                win = UpstreamCombustionWindow.model_validate(resp.json())
        except HTTPException:
            raise
        except (httpx.HTTPError, ValueError, TypeError, ValidationError) as exc:
            raise HTTPException(502, "燃煤能效服务不可用或燃烧窗口数据无效") from exc

        regime = win.load_regime
        recommended_o2 = Decimal(str(win.recommended_o2_pct))
        planned_o2 = (
            Decimal(str(control.planned_flue_o2_pct))
            if control.planned_flue_o2_pct is not None
            else recommended_o2
        )
        o2_band = (Decimal(str(win.o2_operating_band_pct[0])), Decimal(str(win.o2_operating_band_pct[1])))
        upstream_floor = Decimal(str(win.min_safe_vdaf_pct))
        declared_floor = Decimal(str(control.minimum_vdaf_pct)) if control.minimum_vdaf_pct is not None else Decimal("0")
        min_vdaf = max(upstream_floor, declared_floor)
        provenance["efficiency_window"] = {
            "efficiency_source_instance": instance,
            "window": win.model_dump(),
        }

    if control.nox_limit_basis == "operator_declared_limit":
        limit_nox = Decimal(str(control.limit_nox_mg_nm3))
    else:
        ebase = (settings.EMISSION_MONITORING_URL or "").rstrip("/")
        etoken = (settings.EMISSION_READ_TOKEN or "").strip()
        einstance = (settings.EMISSION_SOURCE_INSTANCE or "").strip()
        if not ebase or not etoken or not einstance:
            raise HTTPException(503, "请配置环保监测服务、只读凭据及来源实例")
        try:
            with httpx.Client(timeout=3.0, headers={"Authorization": "Bearer " + etoken}) as client:
                resp = client.get(f"{ebase}/api/standards", params={"is_active": "true"})
                resp.raise_for_status()
                items = resp.json()["data"]
                if not isinstance(items, list):
                    raise ValueError("standards list expected")
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            raise HTTPException(502, "环保监测服务不可用或标准数据不完整") from exc

        matched = [it for it in items if isinstance(it, dict) and it.get("code") == control.nox_standard_code]
        if len(matched) != 1:
            raise HTTPException(409, "无法定位唯一启用的 NOx 排放标准")
        try:
            std_rec = NoxStandardRecord.model_validate(matched[0])
            ref_o2 = Decimal(str(std_rec.reference_o2))
        except (ValidationError, InvalidOperation) as exc:
            raise HTTPException(502, "环保监测服务 NOx 标准数据不完整") from exc
        if ref_o2 != Decimal("6"):
            raise HTTPException(409, "燃煤锅炉 NOx 校核仅适用 6% 基准氧排放标准")
        limit_nox = Decimal(str(std_rec.limit_nox))
        provenance["nox_standard"] = {
            "emission_source_instance": einstance,
            "standard": std_rec.model_dump(),
        }

    ctx = {
        "load_regime": regime,
        "recommended_o2": recommended_o2,
        "planned_o2": planned_o2,
        "o2_band": o2_band,
        "min_vdaf": min_vdaf,
        "limit_nox": limit_nox,
    }
    return ctx, (provenance or None)


def build_volatile_map(control: CombustionControl, used_ids: set[int], assays: dict | None) -> dict[int, tuple[Decimal, Decimal]]:
    """返回 batch_id -> (volatile_mass_factor, daf_mass_factor)。"""
    mapping: dict[int, tuple[Decimal, Decimal]] = {}
    if control.volatile_basis == "operator_declared_vdaf":
        assert control.volatile_quotes is not None
        ids = [q.yard_batch_id for q in control.volatile_quotes]
        if len(set(ids)) != len(ids) or set(ids) != used_ids:
            raise HTTPException(422, "每个使用的煤场批次须提供唯一的干燥无灰基挥发分声明")
        for q in control.volatile_quotes:
            mapping[q.yard_batch_id] = (Decimal(str(q.vdaf_pct)), Decimal("1"))
        return mapping

    if assays is None:
        raise HTTPException(422, "factory_assay_vdaf 口径仅可用于关联入厂化验的配煤比较")
    for batch_id in used_ids:
        if batch_id not in assays:
            raise HTTPException(409, f"批次 {batch_id} 缺少入厂化验关联")
        assay, _ = assays[batch_id]
        if (
            assay.volatile_matter is None
            or assay.ash_content is None
            or assay.measurement_bases.get("volatile_matter") != "d"
            or assay.measurement_units.get("volatile_matter") != "%"
            or assay.measurement_bases.get("ash_content") != "d"
            or assay.measurement_units.get("ash_content") != "%"
        ):
            raise HTTPException(409, f"化验 {assay.id} 缺少干燥基挥发分(Vd)或灰分(Ad)有效口径")
        vd = Decimal(str(assay.volatile_matter))
        ad = Decimal(str(assay.ash_content))
        mt = Decimal(str(assay.moisture_total))
        dry_share = (Decimal("100") - mt) / Decimal("100")
        daf_share = dry_share * (Decimal("100") - ad) / Decimal("100")
        if daf_share <= 0 or vd > (Decimal("100") - ad):
            raise HTTPException(409, f"化验 {assay.id} 挥发分与灰分数据超出物理可燃基范围")
        vol_share = dry_share * vd
        mapping[batch_id] = (vol_share, daf_share)
    return mapping


def summarize_plan_combustion(
    plan,
    volatile_map: dict[int, tuple[Decimal, Decimal]],
    control: CombustionControl,
    ctx: dict,
) -> tuple[dict, list[str]]:
    vol_num = Decimal("0")
    daf_den = Decimal("0")
    for p in plan:
        mass = Decimal(str(p.tonnes))
        v_factor, daf_factor = volatile_map[p.batch_id]
        vol_num += mass * v_factor
        daf_den += mass * daf_factor

    blend_vdaf = vol_num / daf_den

    min_vdaf: Decimal = ctx["min_vdaf"]
    planned_o2: Decimal = ctx["planned_o2"]
    rec_o2: Decimal = ctx["recommended_o2"]
    o2_band = ctx["o2_band"]
    limit_nox: Decimal = ctx["limit_nox"]

    reasons: list[str] = []
    flame_stable = blend_vdaf >= min_vdaf
    if not flame_stable:
        reasons.append("混煤挥发分低于稳燃下限")

    o2_in_band = True
    if o2_band is not None and not (o2_band[0] <= planned_o2 <= o2_band[1]):
        o2_in_band = False
        reasons.append("计划运行氧量超出机组建议配风区间")

    base_nox = Decimal(str(control.base_raw_nox_mg_nm3))
    k_o2 = Decimal(str(control.o2_nox_sensitivity_mg_per_pct))
    k_v = Decimal(str(control.low_volatile_nox_sensitivity))
    scr = Decimal(str(control.scr_efficiency_pct))

    o2_excess = max(Decimal("0"), planned_o2 - Decimal("3.0"))
    low_v_gap = max(Decimal("0"), Decimal("25.0") - blend_vdaf)
    raw_nox = base_nox + o2_excess * k_o2 + low_v_gap * k_v
    emitted_nox = raw_nox * (Decimal("100") - scr) / Decimal("100")
    nox_margin = limit_nox - emitted_nox

    if emitted_nox > limit_nox:
        reasons.append("预计SCR出口NOx超排放限值")

    summary = {
        "reference_o2_pct": 6.0,
        "load_regime": ctx["load_regime"],
        "blend_vdaf_pct": _round2(blend_vdaf),
        "minimum_vdaf_pct": _round2(min_vdaf),
        "flame_stable": flame_stable,
        "recommended_o2_pct": _round2(rec_o2),
        "planned_flue_o2_pct": _round2(planned_o2),
        "o2_within_band": o2_in_band,
        "furnace_raw_nox_mg_nm3": _round2(raw_nox),
        "emitted_nox_mg_nm3": _round2(emitted_nox),
        "limit_nox_mg_nm3": _round2(limit_nox),
        "nox_margin_mg_nm3": _round2(nox_margin),
    }
    return summary, reasons
