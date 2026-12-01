"""煤场滚动库存预测（零消耗、断档、同煤种多批次、缺数标注）与引用出入库单防二次扣账回归验证。"""
from datetime import datetime
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.api.deps import create_access_token, get_db
from app.database import Base
from app.main import app
from app.models.stock_in import StockIn
from app.models.stock_out import StockOut, StockOutStatus
from app.models.user import User, UserRole
from app.models.yard import CoalYard
from app.models.yard_operation import YardOperationLog


@pytest.fixture
def yard_ctx(tmp_path):
    url = os.environ.get("YARD_TEST_DATABASE_URL", f"sqlite:///{tmp_path / 'forecast_ops.db'}")
    schema = None
    admin_engine = None
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})
    else:
        schema = "yard_forecast_" + uuid4().hex
        admin_engine = create_engine(url)
        with admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    with factory() as db:
        for role in UserRole:
            db.add(User(username=role.value, hashed_password="unused", role=role, is_active=True))
        yard_a = CoalYard(code="DQ-F01", name="模拟一号动力煤区", designated_coal_type="动力煤", capacity=2000)
        yard_b = CoalYard(code="DQ-F02", name="模拟二号褐煤区", designated_coal_type="褐煤", capacity=1000)
        db.add_all([yard_a, yard_b])
        db.flush()

        # 同煤种（动力煤）两个不同批次：其中第二批故意缺失热值以验证缺数标注
        b1 = StockIn(
            stockin_no="IN-SIM-STEAM-01",
            yard_id=yard_a.id,
            coal_type="动力煤",
            quantity=150.250,
            remaining_quantity=120.250,
            calorific_value=5500.0,
            sulfur=0.62,
            stocked_at=datetime(2026, 11, 25, 8, 0),
        )
        b2 = StockIn(
            stockin_no="IN-SIM-STEAM-02",
            yard_id=yard_a.id,
            coal_type="动力煤",
            quantity=79.750,
            remaining_quantity=79.750,
            calorific_value=None,
            sulfur=0.55,
            stocked_at=datetime(2026, 11, 28, 9, 0),
        )
        b3 = StockIn(
            stockin_no="IN-SIM-LIG-01",
            yard_id=yard_b.id,
            coal_type="褐煤",
            quantity=50.000,
            remaining_quantity=50.000,
            calorific_value=3800.0,
            sulfur=0.45,
            stocked_at=datetime(2026, 11, 29, 10, 0),
        )
        db.add_all([b1, b2, b3])
        db.flush()

        fifo_done = [
            {
                "stockin_no": "IN-SIM-STEAM-01",
                "stocked_at": "2026-11-25T08:00:00",
                "taken": 30.0,
                "remaining_after": 120.25,
            }
        ]
        out_completed = StockOut(
            stockout_no="OUT-SIM-01",
            yard_id=yard_a.id,
            coal_type="动力煤",
            quantity=30.000,
            destination="模拟#1机组原煤仓",
            delivered_at=datetime(2026, 11, 30, 10, 0),
            fifo_breakdown=json.dumps(fifo_done),
            status=StockOutStatus.COMPLETED,
        )
        out_pending = StockOut(
            stockout_no="OUT-SIM-PENDING",
            yard_id=yard_a.id,
            coal_type="动力煤",
            quantity=60.000,
            destination="模拟#2机组原煤仓",
            delivered_at=datetime(2026, 11, 30, 14, 0),
            requires_approval=True,
            status=StockOutStatus.PENDING_APPROVAL,
        )
        db.add_all([out_completed, out_pending])
        db.commit()
        ids = {
            "yard_a": yard_a.id,
            "yard_b": yard_b.id,
            "b1": b1.id,
            "b2": b2.id,
            "b3": b3.id,
            "out_completed": out_completed.id,
            "out_pending": out_pending.id,
        }

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    headers = {
        role.value: {"Authorization": "Bearer " + create_access_token(role.value)}
        for role in UserRole
    }
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(client=client, factory=factory, headers=headers, ids=ids)
    finally:
        app.dependency_overrides.pop(get_db, None)
        if schema is None:
            Base.metadata.drop_all(engine)
        engine.dispose()
        if admin_engine is not None and schema is not None:
            with admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin_engine.dispose()


def test_forecast_zero_consumption_multi_batch_and_missing_annotations(yard_ctx):
    client = yard_ctx.client
    headers = yard_ctx.headers

    assert (
        client.post(
            "/api/forecast/simulate",
            json={"start_date": "2026-12-02", "horizon_days": 3},
        ).status_code
        == 401
    )

    # 场景 1：同煤种不同批次精确汇总（120.250 + 79.750 = 200.000）+ 零消耗 + 缺数标注
    zero_resp = client.post(
        "/api/forecast/simulate",
        headers=headers["VIEWER"],
        json={
            "start_date": "2026-12-02",
            "horizon_days": 3,
            "coal_type": "动力煤",
            "default_daily_consumption_tonnes": 0,
            "simulated_arrivals": [
                {
                    "arrival_date": "2026-12-03",
                    "coal_type": "动力煤",
                    "tonnes": 30.500,
                    "source_note": "模拟专列到货",
                },
                {
                    "arrival_date": "2026-12-03",
                    "coal_type": "褐煤",
                    "tonnes": 99.000,
                    "source_note": "非目标煤种应被忽略并标注假设",
                },
            ],
        },
    )
    assert zero_resp.status_code == 200, zero_resp.text
    zero_data = zero_resp.json()["data"]
    assert zero_data["opening_tonnes"] == "200.000"
    assert zero_data["coal_type_opening_breakdown"][0]["batch_count"] == 2
    assert zero_data["total_simulated_arrival_tonnes"] == "30.500"
    assert zero_data["total_planned_consumption_tonnes"] == "0.000"
    assert zero_data["ending_tonnes"] == "230.500"
    assert zero_data["supply_status"] == "ZERO_CONSUMPTION"
    assert zero_data["estimated_opening_days_of_supply"] is None
    assert any(m["kind"] == "batch_quality_missing" and m["stockin_no"] == "IN-SIM-STEAM-02" for m in zero_data["missing_data"])

    # 场景 2：未提供部分日期日耗（标注缺数）+ 中途断档预警与后续补库恢复
    stockout_resp = client.post(
        "/api/forecast/simulate",
        headers=headers["VIEWER"],
        json={
            "start_date": "2026-12-02",
            "horizon_days": 4,
            "coal_type": "动力煤",
            "safety_floor_tonnes": 80,
            "simulated_arrivals": [
                {
                    "arrival_date": "2026-12-04",
                    "coal_type": "动力煤",
                    "tonnes": 90.000,
                    "source_note": "模拟应急补库批次",
                }
            ],
            "daily_consumption": [
                {"consume_date": "2026-12-02", "tonnes": 130.000},
                {"consume_date": "2026-12-03", "tonnes": 110.000},
                {"consume_date": "2026-12-04", "tonnes": 50.000},
            ],
        },
    )
    assert stockout_resp.status_code == 200, stockout_resp.text
    st_data = stockout_resp.json()["data"]
    assert st_data["supply_status"] == "STOCKOUT_RISK"
    assert st_data["first_below_safety_floor_date"] == "2026-12-02"
    assert st_data["first_stockout_date"] == "2026-12-03"
    assert st_data["total_shortfall_tonnes"] == "40.000"
    assert st_data["ending_tonnes"] == "40.000"
    assert st_data["daily_series"][1]["actual_consumption_tonnes"] == "70.000"
    assert st_data["daily_series"][1]["shortfall_tonnes"] == "40.000"
    assert st_data["daily_series"][3]["consumption_source"] == "missing_assumed_zero"
    assert any(
        m["kind"] == "daily_consumption_missing" and m["dates"] == ["2026-12-05"]
        for m in st_data["missing_data"]
    )


def test_operation_logs_reference_movements_without_double_deducting_and_keep_pp060(yard_ctx):
    client = yard_ctx.client
    headers = yard_ctx.headers
    ids = yard_ctx.ids
    factory = yard_ctx.factory

    def _snapshot_remaining():
        with factory() as db:
            return {
                row.id: row.remaining_quantity
                for row in db.query(StockIn).order_by(StockIn.id).all()
            }

    before_remaining = _snapshot_remaining()

    stack_body = {
        "request_id": str(uuid4()),
        "operation_type": "STACKING",
        "yard_id": ids["yard_a"],
        "stockin_id": ids["b1"],
        "tonnes_handled": 150.250,
        "operated_at": "2026-11-25T09:30:00",
        "equipment_label": "模拟斗轮机 DQL-01",
        "notes": "模拟入场归垛整形",
    }
    assert client.post("/api/operations", json=stack_body).status_code == 401
    assert client.post("/api/operations", headers=headers["VIEWER"], json=stack_body).status_code == 403

    # 未关联单据或关联待审批出场单均拒绝
    assert (
        client.post(
            "/api/operations",
            headers=headers["OPERATOR"],
            json={
                "request_id": str(uuid4()),
                "operation_type": "RECLAIMING",
                "yard_id": ids["yard_a"],
                "tonnes_handled": 10.0,
                "operated_at": "2026-11-30T11:00:00",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/operations",
            headers=headers["OPERATOR"],
            json={
                "request_id": str(uuid4()),
                "operation_type": "RECLAIMING",
                "yard_id": ids["yard_a"],
                "stockout_id": ids["out_pending"],
                "tonnes_handled": 10.0,
                "operated_at": "2026-11-30T15:00:00",
            },
        ).status_code
        == 409
    )

    # 正常登记归垛与取煤作业记录，并校验幂等重放与篡改拦截
    created_stack = client.post("/api/operations", headers=headers["OPERATOR"], json=stack_body)
    assert created_stack.status_code == 200, created_stack.text
    assert created_stack.json()["data"]["inventory_impact"] == "NONE_REFERENCE_ONLY"
    assert created_stack.json()["data"]["yard_remaining_tonnes"] == "200.000"
    assert created_stack.json()["data"]["replayed"] is False

    replay_stack = client.post("/api/operations", headers=headers["OPERATOR"], json=stack_body)
    assert replay_stack.status_code == 200
    assert replay_stack.json()["data"]["replayed"] is True
    assert (
        client.post(
            "/api/operations",
            headers=headers["OPERATOR"],
            json=dict(stack_body, tonnes_handled=10.0),
        ).status_code
        == 409
    )

    reclaim_body = {
        "request_id": str(uuid4()),
        "operation_type": "RECLAIMING",
        "yard_id": ids["yard_a"],
        "stockout_id": ids["out_completed"],
        "stockin_id": ids["b1"],
        "tonnes_handled": 30.000,
        "operated_at": "2026-11-30T10:30:00",
        "equipment_label": "模拟斗轮机 DQL-01",
    }
    created_reclaim = client.post("/api/operations", headers=headers["OPERATOR"], json=reclaim_body)
    assert created_reclaim.status_code == 200, created_reclaim.text
    assert created_reclaim.json()["data"]["referenced_stockout_no"] == "OUT-SIM-01"
    assert created_reclaim.json()["data"]["referenced_stockin_no"] == "IN-SIM-STEAM-01"

    # 超出出场单核准吨数的取煤记录拒绝
    assert (
        client.post(
            "/api/operations",
            headers=headers["OPERATOR"],
            json=dict(reclaim_body, request_id=str(uuid4()), tonnes_handled=30.001),
        ).status_code
        == 409
    )

    # 核心断言：所有批次剩余库存分毫不差，绝无二次扣减！
    assert _snapshot_remaining() == before_remaining
    with factory() as db:
        assert db.query(YardOperationLog).count() == 2

    listed = client.get(f"/api/operations?yard_id={ids['yard_a']}", headers=headers["VIEWER"])
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 2

    # 校验既有 PP-060 成本与标煤单价比较能力保持完好，且读取未被二次扣减的原库存
    blend_resp = client.post(
        "/api/blends/compare",
        headers=headers["VIEWER"],
        json={
            "unit": "模拟#1机组",
            "quality_basis": "operator_confirmed_as_received",
            "minimum_kcal_kg": 4800.0,
            "maximum_sulfur_pct": 0.8,
            "plan_a": [
                {"batch_id": ids["b1"], "tonnes": 80.0},
                {"batch_id": ids["b3"], "tonnes": 20.0},
            ],
            "plan_b": [
                {"batch_id": ids["b1"], "tonnes": 60.0},
                {"batch_id": ids["b3"], "tonnes": 40.0},
            ],
            "pricing": {
                "cost_basis": "operator_confirmed_same_basis",
                "tax_scope": "tax_included",
                "delivery_scope": "arrival_plant",
                "quotes": [
                    {"yard_batch_id": ids["b1"], "cny_per_tonne": 780.00, "price_evidence": "模拟合同A"},
                    {"yard_batch_id": ids["b3"], "cny_per_tonne": 460.00, "price_evidence": "模拟合同B"},
                ],
            },
        },
    )
    assert blend_resp.status_code == 200, blend_resp.text
    blend_data = blend_resp.json()["data"]
    assert blend_data["plan_a"]["feasible"] is True
    assert blend_data["cost_comparison"]["cheaper_standard_coal_plan"] in ("plan_a", "plan_b", "equal")
