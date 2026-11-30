from app.models.stock_in import StockIn
from tests.test_stockout_evidence import api  # noqa: F401


def test_compare_common_snapshot(api):
    with api.factory() as db:
        row = db.get(StockIn, api.in_id)
        row.calorific_value, row.sulfur = 5000, 1
        other = StockIn(stockin_no="IN-2", yard_id=row.yard_id, coal_type="coal", quantity=3,
                        remaining_quantity=3, stocked_at=row.stocked_at, calorific_value=4000, sulfur=2)
        db.add(other)
        db.commit()
        second = other.id
    body = dict(unit="模拟一号", quality_basis="operator_confirmed_as_received", minimum_kcal_kg=4500,
                maximum_sulfur_pct=1.5, plan_a=[dict(batch_id=api.in_id, tonnes=4)],
                plan_b=[dict(batch_id=second, tonnes=2), dict(batch_id=api.in_id, tonnes=2)])

    def post():
        return api.client.post("/api/blends/compare", headers=api.headers, json=body)

    result = post().json()["data"]
    assert result["plan_a"]["feasible"]
    assert result["plan_b"] == dict(feasible=True, reasons=[], tonnes=4, kcal_kg=4500, sulfur_pct=1.5)
    body["plan_b"] = [dict(batch_id=second, tonnes=4)]
    assert len(post().json()["data"]["plan_b"]["reasons"]) == 3
    with api.factory() as db:
        row = db.get(StockIn, second)
        assert row.remaining_quantity == 3
        row.sulfur = None
        db.commit()
    result = post().json()["data"]["plan_b"]
    assert not result["feasible"] and result["sulfur_pct"] is None
    body["plan_b"][0]["tonnes"] = 1
    assert post().status_code == 422
