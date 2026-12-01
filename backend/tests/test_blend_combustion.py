"""配煤方案稳燃挥发分下限（Vdaf）与机组运行氧量 / SCR 脱硝 NOx 耦合回归测试。"""
from datetime import datetime
import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.api.deps import create_access_token, get_db
from app.config import settings
from app.database import Base
from app.main import app
from app.models.stock_in import StockIn
from app.models.user import User, UserRole
from app.models.yard import CoalYard


@pytest.fixture
def comb_ctx(tmp_path):
    url = os.environ.get("YARD_TEST_DATABASE_URL", f"sqlite:///{tmp_path / 'blend_comb.db'}")
    schema = None
    admin_engine = None
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})
    else:
        schema = "yard_comb_" + uuid4().hex
        admin_engine = create_engine(url)
        with admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    with factory() as db:
        db.add(User(username="viewer-comb", hashed_password="unused", role=UserRole.VIEWER, is_active=True))
        y1 = CoalYard(code="DQ-C1", name="模拟高挥发烟煤区", designated_coal_type="烟煤", capacity=1000)
        y2 = CoalYard(code="DQ-C2", name="模拟低挥发贫煤区", designated_coal_type="贫瘦煤", capacity=1000)
        db.add_all([y1, y2])
        db.flush()

        bit = StockIn(
            stockin_no="IN-COMB-BIT",
            yard_id=y1.id,
            coal_type="烟煤",
            quantity=300.0,
            remaining_quantity=300.0,
            calorific_value=5400.0,
            sulfur=0.65,
            stocked_at=datetime(2026, 11, 25, 8, 0),
        )
        lean = StockIn(
            stockin_no="IN-COMB-LEAN",
            yard_id=y2.id,
            coal_type="贫瘦煤",
            quantity=300.0,
            remaining_quantity=300.0,
            calorific_value=5600.0,
            sulfur=0.55,
            stocked_at=datetime(2026, 11, 26, 8, 0),
        )
        db.add_all([bit, lean])
        db.commit()
        ids = {"bit": bit.id, "lean": lean.id}

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    headers = {"Authorization": "Bearer " + create_access_token("viewer-comb")}
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(client=client, headers=headers, ids=ids)
    finally:
        app.dependency_overrides.pop(get_db, None)
        if schema is None:
            Base.metadata.drop_all(engine)
        engine.dispose()
        if admin_engine is not None and schema is not None:
            with admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin_engine.dispose()


def test_declared_flame_stability_and_o2_nox_coupling(comb_ctx):
    client = comb_ctx.client
    headers = comb_ctx.headers
    ids = comb_ctx.ids

    resp = client.post(
        "/api/blends/compare",
        headers=headers,
        json={
            "unit": "模拟U-01",
            "quality_basis": "operator_confirmed_as_received",
            "minimum_kcal_kg": 5000.0,
            "maximum_sulfur_pct": 1.0,
            "plan_a": [
                {"batch_id": ids["bit"], "tonnes": 70.0},
                {"batch_id": ids["lean"], "tonnes": 30.0},
            ],
            "plan_b": [
                {"batch_id": ids["bit"], "tonnes": 20.0},
                {"batch_id": ids["lean"], "tonnes": 80.0},
            ],
            "combustion_control": {
                "volatile_basis": "operator_declared_vdaf",
                "window_basis": "operator_declared_window",
                "nox_limit_basis": "operator_declared_limit",
                "reference_o2_pct": 6.0,
                "load_mw": 240.0,
                "capacity_mw": 600.0,
                "planned_flue_o2_pct": 4.5,
                "minimum_vdaf_pct": 22.0,
                "base_raw_nox_mg_nm3": 260.0,
                "o2_nox_sensitivity_mg_per_pct": 42.0,
                "low_volatile_nox_sensitivity": 6.5,
                "scr_efficiency_pct": 85.0,
                "limit_nox_mg_nm3": 50.0,
                "volatile_quotes": [
                    {"yard_batch_id": ids["bit"], "vdaf_pct": 32.0, "volatile_evidence": "模拟烟煤Vdaf台账"},
                    {"yard_batch_id": ids["lean"], "vdaf_pct": 13.0, "volatile_evidence": "模拟贫瘦煤Vdaf台账"},
                ],
                "assumption_evidence": "模拟深度调峰40%负荷下稳燃与SCR脱硝边界",
            },
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    # 方案 A：Vdaf = 0.7*32 + 0.3*13 = 26.30% >= 22.0%，SCR 出口 NOx = (260 + 1.5*42) * 0.15 = 48.45 <= 50
    assert data["plan_a"]["feasible"] is True
    assert data["plan_a"]["combustion"]["load_regime"] == "DEEP_PEAK_SHAVING"
    assert data["plan_a"]["combustion"]["blend_vdaf_pct"] == 26.30
    assert data["plan_a"]["combustion"]["emitted_nox_mg_nm3"] == 48.45

    # 方案 B：贫瘦煤占比过高，Vdaf = 16.80% < 22.0% 稳燃不过关，且低挥发分抬升 NOx 至 56.45 > 50
    assert data["plan_b"]["feasible"] is False
    assert "混煤挥发分低于稳燃下限" in data["plan_b"]["reasons"]
    assert "预计SCR出口NOx超排放限值" in data["plan_b"]["reasons"]
    assert data["plan_b"]["combustion"]["blend_vdaf_pct"] == 16.80
    assert data["plan_b"]["combustion"]["emitted_nox_mg_nm3"] == 56.45


def test_cross_service_lab_vdaf_efficiency_window_and_nox_standard(comb_ctx, monkeypatch):
    client = comb_ctx.client
    headers = comb_ctx.headers
    ids = comb_ctx.ids

    req_body = {
        "unit": "U-01",
        "quality_basis": "factory_assay",
        "minimum_kcal_kg": 4800.0,
        "maximum_sulfur_pct": 1.0,
        "plan_a": [
            {"batch_id": ids["bit"], "tonnes": 80.0},
            {"batch_id": ids["lean"], "tonnes": 20.0},
        ],
        "plan_b": [
            {"batch_id": ids["bit"], "tonnes": 25.0},
            {"batch_id": ids["lean"], "tonnes": 75.0},
        ],
        "links": [
            {"yard_batch_id": ids["bit"], "quality_batch_id": 101, "test_id": 501, "mapping_evidence": "模拟取样单1"},
            {"yard_batch_id": ids["lean"], "quality_batch_id": 102, "test_id": 502, "mapping_evidence": "模拟取样单2"},
        ],
        "combustion_control": {
            "volatile_basis": "factory_assay_vdaf",
            "window_basis": "efficiency_service_window",
            "nox_limit_basis": "emission_service_standard",
            "reference_o2_pct": 6.0,
            "efficiency_unit_code": "U-01",
            "load_mw": 240.0,
            "planned_flue_o2_pct": 4.8,
            "scr_efficiency_pct": 86.0,
            "nox_standard_code": "ULTRA-LOW-COAL",
            "assumption_evidence": "跨仓读取化验Vd/Ad、能效负荷氧量窗口与环保6%基准氧NOx限值",
        },
    }

    monkeypatch.setattr(settings, "QUALITY_SYSTEM_URL", "https://quality.example")
    monkeypatch.setattr(settings, "QUALITY_READ_TOKEN", "quality-token")
    monkeypatch.setattr(settings, "QUALITY_SOURCE_INSTANCE", "quality-sim")

    # 未配置能效服务时应返回 503
    orig_get = httpx.Client.get

    def fake_quality_only(self_client, url, *args, **kwargs):
        url_str = str(url)
        if url_str.startswith("https://quality.example"):
            params = kwargs.get("params") or {}
            bid = int(params["batch_id"])
            if bid == 101:
                # Vd=28%, Ad=20%, Mt=10% => Vdaf = 28 / 80 * 100 = 35.0%
                item = {
                    "id": 501,
                    "batch_id": 101,
                    "test_type": "FACTORY",
                    "calorific_value_net": 5300.0,
                    "sulfur_content": 0.60,
                    "moisture_total": 10.0,
                    "volatile_matter": 28.0,
                    "ash_content": 20.0,
                    "measurement_bases": {
                        "calorific_value_net": "ar",
                        "sulfur_content": "d",
                        "moisture_total": "ar",
                        "volatile_matter": "d",
                        "ash_content": "d",
                    },
                    "measurement_units": {
                        "calorific_value_net": "kcal/kg",
                        "sulfur_content": "%",
                        "moisture_total": "%",
                        "volatile_matter": "%",
                        "ash_content": "%",
                    },
                }
            else:
                # Vd=10.5%, Ad=25%, Mt=8% => Vdaf = 10.5 / 75 * 100 = 14.0%
                item = {
                    "id": 502,
                    "batch_id": 102,
                    "test_type": "FACTORY",
                    "calorific_value_net": 5500.0,
                    "sulfur_content": 0.50,
                    "moisture_total": 8.0,
                    "volatile_matter": 10.5,
                    "ash_content": 25.0,
                    "measurement_bases": {
                        "calorific_value_net": "ar",
                        "sulfur_content": "d",
                        "moisture_total": "ar",
                        "volatile_matter": "d",
                        "ash_content": "d",
                    },
                    "measurement_units": {
                        "calorific_value_net": "kcal/kg",
                        "sulfur_content": "%",
                        "moisture_total": "%",
                        "volatile_matter": "%",
                        "ash_content": "%",
                    },
                }
            return httpx.Response(200, request=httpx.Request("GET", url_str), json={"data": {"total": 1, "items": [item]}})
        return orig_get(self_client, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "get", fake_quality_only)
    assert client.post("/api/blends/compare-lab", headers=headers, json=req_body).status_code == 503

    monkeypatch.setattr(settings, "EFFICIENCY_SYSTEM_URL", "https://efficiency.example")
    monkeypatch.setattr(settings, "EFFICIENCY_READ_TOKEN", "eff-token")
    monkeypatch.setattr(settings, "EFFICIENCY_SOURCE_INSTANCE", "eff-sim")
    monkeypatch.setattr(settings, "EMISSION_MONITORING_URL", "https://emission.example")
    monkeypatch.setattr(settings, "EMISSION_READ_TOKEN", "em-token")
    monkeypatch.setattr(settings, "EMISSION_SOURCE_INSTANCE", "em-sim")

    standards = [
        {
            "id": 2,
            "code": "ULTRA-LOW-COAL",
            "name": "燃煤超低排放NOx（模拟）",
            "standard_type": "ULTRA_LOW",
            "limit_nox": 50.0,
            "reference_o2": 6.0,
            "is_active": True,
        }
    ]

    def fake_all_upstreams(self_client, url, *args, **kwargs):
        url_str = str(url)
        if url_str.startswith("https://efficiency.example"):
            assert self_client.headers.get("Authorization") == "Bearer eff-token"
            return httpx.Response(
                200,
                request=httpx.Request("GET", url_str),
                json={
                    "contract_version": "unit-combustion-window/v1",
                    "source_system": "coal-unit-efficiency",
                    "unit_code": "U-01",
                    "capacity_mw": 600.0,
                    "load_mw": 240.0,
                    "load_ratio": 0.4,
                    "load_regime": "DEEP_PEAK_SHAVING",
                    "recommended_o2_pct": 4.8,
                    "o2_operating_band_pct": [4.2, 5.6],
                    "min_safe_vdaf_pct": 22.0,
                    "recommended_mill_combo": "投运 B/C/D 三磨，集中下层、保火检稳定",
                },
            )
        if url_str.startswith("https://emission.example"):
            assert self_client.headers.get("Authorization") == "Bearer em-token"
            return httpx.Response(200, request=httpx.Request("GET", url_str), json={"data": standards})
        return fake_quality_only(self_client, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "get", fake_all_upstreams)
    ok_resp = client.post("/api/blends/compare-lab", headers=headers, json=req_body)
    assert ok_resp.status_code == 200, ok_resp.text
    ok_data = ok_resp.json()["data"]
    assert ok_data["combustion_provenance"]["efficiency_window"]["efficiency_source_instance"] == "eff-sim"
    assert ok_data["combustion_provenance"]["nox_standard"]["emission_source_instance"] == "em-sim"
    assert ok_data["plan_a"]["feasible"] is True
    assert ok_data["plan_b"]["feasible"] is False
    assert "混煤挥发分低于稳燃下限" in ok_data["plan_b"]["reasons"]

    # 运行氧量超出能效服务建议配风区间 [4.2, 5.6] -> 标记不可行
    out_of_band = dict(req_body)
    out_of_band["combustion_control"] = {**req_body["combustion_control"], "planned_flue_o2_pct": 6.0}
    oob_resp = client.post("/api/blends/compare-lab", headers=headers, json=out_of_band)
    assert oob_resp.status_code == 200
    assert "计划运行氧量超出机组建议配风区间" in oob_resp.json()["data"]["plan_a"]["reasons"]

    # 若误引用 15% 燃机基准氧标准，必须 409 拒绝
    standards[0]["reference_o2"] = 15.0
    assert client.post("/api/blends/compare-lab", headers=headers, json=req_body).status_code == 409
