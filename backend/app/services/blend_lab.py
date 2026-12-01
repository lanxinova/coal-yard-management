"""Read one factory assay per declared source batch from the configured quality service."""
from decimal import Decimal
from typing import Annotated, Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from app.config import settings

Id = Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]
Percent = Annotated[float, Field(strict=True, ge=0, le=100)]


class LabLink(BaseModel):
    yard_batch_id: Id
    quality_batch_id: Id
    test_id: Id
    mapping_evidence: Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S")]


class Assay(BaseModel):
    id: Id
    batch_id: Id
    test_type: Literal["FACTORY"]
    calorific_value_net: Annotated[float, Field(strict=True, gt=0, le=10000)]
    sulfur_content: Percent
    moisture_total: Annotated[float, Field(strict=True, ge=0, lt=100)]
    volatile_matter: Percent | None = None
    ash_content: Annotated[float, Field(strict=True, ge=0, lt=100)] | None = None
    measurement_bases: dict[str, str]
    measurement_units: dict[str, str]


def read_assays(links):
    base = settings.QUALITY_SYSTEM_URL.rstrip("/")
    if not base or not settings.QUALITY_READ_TOKEN or not settings.QUALITY_SOURCE_INSTANCE.strip():
        raise HTTPException(503, "请配置煤质服务、只读凭据及来源实例")
    results = {}
    cache = {}
    with httpx.Client(timeout=3, headers={"Authorization": "Bearer " + settings.QUALITY_READ_TOKEN}) as client:
        for link in links:
            if link.quality_batch_id not in cache:
                try:
                    response = client.get(base + "/api/tests", params={
                        "batch_id": link.quality_batch_id, "test_type": "FACTORY", "page_size": 2})
                    response.raise_for_status()
                    data = response.json()["data"]
                    if data["total"] != 1 or len(data["items"]) != 1:
                        raise HTTPException(409, "无法定位唯一入厂化验")
                    cache[link.quality_batch_id] = Assay.model_validate(data["items"][0])
                except (httpx.HTTPError, KeyError, ValueError, TypeError, ValidationError) as exc:
                    raise HTTPException(502, "煤质服务不可用或化验数据不完整") from exc
            assay = cache[link.quality_batch_id]
            if (assay.id, assay.batch_id) != (link.test_id, link.quality_batch_id):
                raise HTTPException(409, "化验编号与来源批次不匹配")
            for field, basis, unit in (("calorific_value_net", "ar", "kcal/kg"),
                                       ("sulfur_content", "d", "%"), ("moisture_total", "ar", "%")):
                if assay.measurement_bases.get(field) != basis or assay.measurement_units.get(field) != unit:
                    raise HTTPException(409, "化验基准或单位不匹配")
            sulfur = Decimal(str(assay.sulfur_content)) * (100 - Decimal(str(assay.moisture_total))) / 100
            results[link.yard_batch_id] = (assay, sulfur)
    return results
