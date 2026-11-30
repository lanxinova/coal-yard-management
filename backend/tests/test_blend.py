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


def test_linked_factory_assay(api, monkeypatch):
    import httpx
    from app.config import settings
    monkeypatch.setattr(settings, 'QUALITY_READ_TOKEN', 'fixture')
    monkeypatch.setattr(settings, 'QUALITY_SYSTEM_URL', 'https://quality.example')
    monkeypatch.setattr(settings, 'QUALITY_SOURCE_INSTANCE', 'fixture')
    record = dict(batch_id=12, id=8, test_type='FACTORY', calorific_value_net=4900,
                  sulfur_content=2, moisture_total=10,
                  measurement_units=dict(calorific_value_net='kcal/kg', sulfur_content='%', moisture_total='%'),
                  measurement_bases=dict(calorific_value_net='ar', sulfur_content='d', moisture_total='ar'))

    def get(client, url, params):
        assert params['batch_id'] == 12 and params['test_type'] == 'FACTORY'
        return httpx.Response(200, request=httpx.Request('GET', url), json={'data': {'total': 1, 'items': [record]}})

    monkeypatch.setattr(httpx.Client, 'get', get)
    plan = [dict(batch_id=api.in_id, tonnes=1)]
    body = dict(unit='一号', quality_basis='factory_assay', minimum_kcal_kg=4900, maximum_sulfur_pct=1.8,
                plan_a=plan, plan_b=plan, links=[dict(yard_batch_id=api.in_id, quality_batch_id=12,
                                                       test_id=8, mapping_evidence='模拟入场单')])

    def post():
        return api.client.post('/api/blends/compare-lab', headers=api.headers, json=body)
    data = post().json()['data']
    assert data['plan_a']['feasible'] and data['plan_a']['sulfur_pct'] == 1.8
    assert data['measurements'][0]['assay']['id'] == 8
    record['measurement_bases']['sulfur_content'] = 'ar'
    assert post().status_code == 409
    record['id'] = 9
    assert post().status_code == 409
    body['links'] = []
    assert post().status_code == 422
