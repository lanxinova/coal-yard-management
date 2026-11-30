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


def test_same_basis_cost_distinguishes_raw_tonne_vs_standard_coal(api):
    """低原煤吨价但低热值的批次，在折合标煤单价（7000 kcal/kg）后反而更贵。"""
    with api.factory() as db:
        high_cv = db.get(StockIn, api.in_id)
        high_cv.calorific_value, high_cv.sulfur = 5500, 0.8
        low_cv = StockIn(
            stockin_no="IN-LOW",
            yard_id=high_cv.yard_id,
            coal_type="coal",
            quantity=10,
            remaining_quantity=6,
            stocked_at=high_cv.stocked_at,
            calorific_value=4000,
            sulfur=1.0,
        )
        db.add(low_cv)
        db.commit()
        low_id = low_cv.id

    # 方案A：纯高卡煤 4t @ 660元/t => 原煤总价 2640.00，标煤单价 660*7000/5500 = 840.00 元/tce
    # 方案B：2t高卡 + 2t低卡(520元/t) => 原煤总价 2360.00（表面省280元），
    #        但加权热值 4750 kcal/kg，折合标煤 2.714tce，标煤单价 2360*7000/19000 = 869.47 元/tce（贵29.47元/tce）
    body = dict(
        unit="模拟二号",
        quality_basis="operator_confirmed_as_received",
        minimum_kcal_kg=4500,
        maximum_sulfur_pct=1.2,
        plan_a=[dict(batch_id=api.in_id, tonnes=4)],
        plan_b=[dict(batch_id=api.in_id, tonnes=2), dict(batch_id=low_id, tonnes=2)],
        pricing=dict(
            cost_basis="operator_confirmed_same_basis",
            tax_scope="tax_included",
            delivery_scope="arrival_plant",
            maximum_std_coal_cny_per_tonne=860,
            quotes=[
                dict(yard_batch_id=api.in_id, cny_per_tonne=660, price_evidence="模拟到厂含税结算单A"),
                dict(yard_batch_id=low_id, cny_per_tonne=520, price_evidence="模拟到厂含税结算单B"),
            ],
        ),
    )
    resp = api.client.post("/api/blends/compare", headers=api.headers, json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["plan_a"]["feasible"] is True
    assert data["plan_a"]["cost"] == dict(
        total_cost_cny=2640.0,
        raw_coal_cny_per_tonne=660.0,
        standard_coal_tonnes=3.143,
        standard_coal_cny_per_tonne=840.0,
        heat_gj=92.11,
        heat_cost_cny_per_gj=28.66,
    )
    # 方案B虽然原煤均价仅 590 元/t，但标煤单价 869.47 > 上限 860，判定不可行
    assert data["plan_b"]["feasible"] is False
    assert data["plan_b"]["reasons"] == ["超过标煤单价上限"]
    assert data["plan_b"]["cost"]["raw_coal_cny_per_tonne"] == 590.0
    assert data["plan_b"]["cost"]["standard_coal_cny_per_tonne"] == 869.47
    comp = data["cost_comparison"]
    assert comp["cheaper_total_cost_plan"] == "plan_b"
    assert comp["cheaper_standard_coal_plan"] == "plan_a"
    assert comp["total_cost_diff_cny"] == 280.0
    assert comp["standard_coal_diff_cny_per_tonne"] == -29.47


def test_pricing_input_boundaries_and_missing_coverage(api):
    for bad_price in [0, -10, 100000.01, 500.125, True, "NaN", "Infinity"]:
        body = dict(
            unit="模拟一号",
            quality_basis="operator_confirmed_as_received",
            minimum_kcal_kg=4500,
            maximum_sulfur_pct=1.5,
            plan_a=[dict(batch_id=api.in_id, tonnes=1)],
            plan_b=[dict(batch_id=api.in_id, tonnes=1)],
            pricing=dict(
                cost_basis="operator_confirmed_same_basis",
                tax_scope="tax_included",
                delivery_scope="arrival_plant",
                quotes=[dict(yard_batch_id=api.in_id, cny_per_tonne=bad_price, price_evidence="模拟单据")],
            ),
        )
        resp = api.client.post("/api/blends/compare", headers=api.headers, json=body)
        assert resp.status_code == 422
        assert "NaN" not in resp.text or '"NaN"' in resp.text

    # 额外未使用批次报价或重复报价均拒绝
    dup_body = dict(
        unit="模拟一号",
        quality_basis="operator_confirmed_as_received",
        minimum_kcal_kg=4500,
        maximum_sulfur_pct=1.5,
        plan_a=[dict(batch_id=api.in_id, tonnes=1)],
        plan_b=[dict(batch_id=api.in_id, tonnes=1)],
        pricing=dict(
            cost_basis="operator_confirmed_same_basis",
            tax_scope="tax_included",
            delivery_scope="arrival_plant",
            quotes=[
                dict(yard_batch_id=api.in_id, cny_per_tonne=600, price_evidence="单据1"),
                dict(yard_batch_id=api.in_id, cny_per_tonne=600, price_evidence="单据2"),
            ],
        ),
    )
    assert api.client.post("/api/blends/compare", headers=api.headers, json=dup_body).status_code == 422


def test_procurement_order_and_factory_assay_joint_cost_contract(api, monkeypatch):
    import httpx
    from app.config import settings

    with api.factory() as db:
        first = db.get(StockIn, api.in_id)
        first.order_no = "PO-202611-001"
        second = StockIn(
            stockin_no="IN-PO-2",
            yard_id=first.yard_id,
            order_no="PO-202611-002",
            coal_type="coal",
            quantity=8,
            remaining_quantity=5,
            stocked_at=first.stocked_at,
        )
        same_order = StockIn(
            stockin_no="IN-PO-1B",
            yard_id=first.yard_id,
            order_no="PO-202611-001",
            coal_type="coal",
            quantity=8,
            remaining_quantity=5,
            stocked_at=first.stocked_at,
        )
        db.add_all([second, same_order])
        db.commit()
        second_id, same_order_id = second.id, same_order.id

    # 未配置采购服务与来源实例时返回 503
    base_payload = dict(
        unit="模拟一号",
        quality_basis="factory_assay",
        cost_basis="procurement_order_same_basis",
        tax_scope="tax_included",
        delivery_scope="arrival_plant",
        minimum_kcal_kg=4800,
        maximum_sulfur_pct=1.8,
        plan_a=[dict(batch_id=api.in_id, tonnes=2), dict(batch_id=same_order_id, tonnes=2)],
        plan_b=[dict(batch_id=second_id, tonnes=4)],
        order_links=[
            dict(yard_batch_id=api.in_id, order_no="PO-202611-001", scope_evidence="模拟合同HT-01含税到厂"),
            dict(yard_batch_id=same_order_id, order_no="PO-202611-001", scope_evidence="模拟合同HT-01含税到厂"),
            dict(yard_batch_id=second_id, order_no="PO-202611-002", scope_evidence="模拟合同HT-02含税到厂"),
        ],
        links=[
            dict(yard_batch_id=api.in_id, quality_batch_id=101, test_id=11, mapping_evidence="模拟采样单1"),
            dict(yard_batch_id=same_order_id, quality_batch_id=101, test_id=11, mapping_evidence="模拟采样单1"),
            dict(yard_batch_id=second_id, quality_batch_id=102, test_id=12, mapping_evidence="模拟采样单2"),
        ],
    )
    assert api.client.post("/api/blends/compare-cost", headers=api.headers, json=base_payload).status_code == 503

    monkeypatch.setattr(settings, "FUEL_PROCUREMENT_URL", "https://procurement.example")
    monkeypatch.setattr(settings, "PROCUREMENT_SOURCE_INSTANCE", "procurement-sim")
    monkeypatch.setattr(settings, "INTEGRATION_SECRET", "shared-token")
    monkeypatch.setattr(settings, "QUALITY_SYSTEM_URL", "https://quality.example")
    monkeypatch.setattr(settings, "QUALITY_SOURCE_INSTANCE", "quality-sim")
    monkeypatch.setattr(settings, "QUALITY_READ_TOKEN", "quality-token")

    orders = {
        "PO-202611-001": dict(order_no="PO-202611-001", status="RECEIVED", unit_price=700.0, contract_no="HT-01"),
        "PO-202611-002": dict(order_no="PO-202611-002", status="PARTIAL_RECEIVED", unit_price=560.0, contract_no="HT-02"),
    }
    assays = {
        101: dict(
            batch_id=101,
            id=11,
            test_type="FACTORY",
            calorific_value_net=5600,
            sulfur_content=1.5,
            moisture_total=10,
            measurement_units=dict(calorific_value_net="kcal/kg", sulfur_content="%", moisture_total="%"),
            measurement_bases=dict(calorific_value_net="ar", sulfur_content="d", moisture_total="ar"),
        ),
        102: dict(
            batch_id=102,
            id=12,
            test_type="FACTORY",
            calorific_value_net=4900,
            sulfur_content=2.0,
            moisture_total=12,
            measurement_units=dict(calorific_value_net="kcal/kg", sulfur_content="%", moisture_total="%"),
            measurement_bases=dict(calorific_value_net="ar", sulfur_content="d", moisture_total="ar"),
        ),
    }
    order_calls = []

    def fake_get(client, url, params=None):
        if url.startswith("https://procurement.example"):
            assert client.headers.get("X-Integration-Token") == "shared-token"
            no = params["order_no"]
            order_calls.append(no)
            if no not in orders:
                return httpx.Response(404, request=httpx.Request("GET", url), json={"detail": "not found"})
            return httpx.Response(200, request=httpx.Request("GET", url), json={"data": orders[no]})
        assert url.startswith("https://quality.example")
        bid = params["batch_id"]
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": {"total": 1, "items": [assays[bid]]}})

    monkeypatch.setattr(httpx.Client, "get", fake_get)

    resp = api.client.post("/api/blends/compare-cost", headers=api.headers, json=base_payload)
    assert resp.status_code == 200, resp.text
    # 同一订单号的两个煤场批次只请求一次采购服务
    assert order_calls == ["PO-202611-001", "PO-202611-002"]
    data = resp.json()["data"]
    assert data["procurement_source_instance"] == "procurement-sim"
    assert data["source_instance"] == "quality-sim"
    # 方案A：5600 kcal/kg, 700 元/t => 标煤单价 875.00 元/tce；干基硫1.5%*(1-10%)=1.35%
    assert data["plan_a"]["feasible"] is True
    assert data["plan_a"]["sulfur_pct"] == 1.35
    assert data["plan_a"]["cost"]["standard_coal_cny_per_tonne"] == 875.0
    # 方案B：4900 kcal/kg, 560 元/t => 标煤单价 800.00 元/tce；干基硫2.0%*(1-12%)=1.76%
    assert data["plan_b"]["feasible"] is True
    assert data["plan_b"]["sulfur_pct"] == 1.76
    assert data["plan_b"]["cost"]["standard_coal_cny_per_tonne"] == 800.0
    assert data["cost_comparison"]["cheaper_standard_coal_plan"] == "plan_b"

    # 伪造别的订单号挂到煤场批次 -> 409
    spoofed = {**base_payload, "order_links": [
        dict(yard_batch_id=api.in_id, order_no="PO-202611-002", scope_evidence="伪造关联"),
        dict(yard_batch_id=same_order_id, order_no="PO-202611-001", scope_evidence="模拟合同HT-01"),
        dict(yard_batch_id=second_id, order_no="PO-202611-002", scope_evidence="模拟合同HT-02"),
    ]}
    assert api.client.post("/api/blends/compare-cost", headers=api.headers, json=spoofed).status_code == 409

    # 已取消的采购订单 -> 409
    orders["PO-202611-002"]["status"] = "CANCELLED"
    assert api.client.post("/api/blends/compare-cost", headers=api.headers, json=base_payload).status_code == 409


def test_exact_cross_multiplication_and_incomplete_quality_cost_fallback(api):
    """循环小数标煤单价比较使用精确交叉乘积，缺煤质批次不输出伪造成本比较。"""
    with api.factory() as db:
        first = db.get(StockIn, api.in_id)
        first.calorific_value, first.sulfur = 3000, 0.9
        second = StockIn(
            stockin_no="IN-RATIO",
            yard_id=first.yard_id,
            coal_type="coal",
            quantity=10,
            remaining_quantity=5,
            stocked_at=first.stocked_at,
            calorific_value=6000,
            sulfur=0.9,
        )
        db.add(second)
        db.commit()
        second_id = second.id

    # 3000 kcal @ 300元/t vs 6000 kcal @ 600元/t => 标煤单价同为 700.00 元/tce（equal），原煤总价差 300 元
    body = dict(
        unit="模拟三号",
        quality_basis="operator_confirmed_as_received",
        minimum_kcal_kg=3000,
        maximum_sulfur_pct=1.5,
        plan_a=[dict(batch_id=api.in_id, tonnes=1)],
        plan_b=[dict(batch_id=second_id, tonnes=1)],
        pricing=dict(
            cost_basis="operator_confirmed_same_basis",
            tax_scope="tax_excluded",
            delivery_scope="departure_port",
            quotes=[
                dict(yard_batch_id=api.in_id, cny_per_tonne=300, price_evidence="模拟车板不含税A"),
                dict(yard_batch_id=second_id, cny_per_tonne=600, price_evidence="模拟车板不含税B"),
            ],
        ),
    )
    data = api.client.post("/api/blends/compare", headers=api.headers, json=body).json()["data"]
    assert data["cost_comparison"]["cheaper_total_cost_plan"] == "plan_a"
    assert data["cost_comparison"]["cheaper_standard_coal_plan"] == "equal"

    with api.factory() as db:
        row = db.get(StockIn, second_id)
        row.calorific_value = None
        db.commit()
    broken = api.client.post("/api/blends/compare", headers=api.headers, json=body).json()["data"]
    assert broken["plan_b"]["cost"] is None
    assert broken["cost_comparison"] is None


def test_fgd_so2_emission_constraint_and_emission_service_contract(api, monkeypatch):
    """校核 6% 基准氧净烟气 SO2 排放限值，并拒绝 15% 燃机基准氧或缺失环保标准。"""
    import httpx
    from app.config import settings

    with api.factory() as db:
        low_s = db.get(StockIn, api.in_id)
        low_s.calorific_value, low_s.sulfur = 5200, 1.0
        high_s = StockIn(
            stockin_no="IN-HIGHS",
            yard_id=low_s.yard_id,
            coal_type="coal",
            quantity=10,
            remaining_quantity=6,
            stocked_at=low_s.stocked_at,
            calorific_value=5200,
            sulfur=1.4,
        )
        db.add(high_s)
        db.commit()
        high_id = high_s.id

    # k_S=0.85, V_gy=5.5 Nm3/kg, FGD=98.9%:
    # 方案A (St,ar=1.0%): 原烟气 20000*1.0*0.85/5.5 = 3090.91 mg/Nm3, 净烟气 = 34.00 mg/Nm3 <= 35 (可行, 裕度 1.00)
    # 方案B (St,ar=1.2%): 原烟气 3709.09 mg/Nm3, 净烟气 = 40.80 mg/Nm3 > 35 (虽未超煤场 1.5% 硫上限，但超环保限值！)
    declared_body = dict(
        unit="模拟一号",
        quality_basis="operator_confirmed_as_received",
        minimum_kcal_kg=5000,
        maximum_sulfur_pct=1.5,
        plan_a=[dict(batch_id=api.in_id, tonnes=4)],
        plan_b=[dict(batch_id=api.in_id, tonnes=2), dict(batch_id=high_id, tonnes=2)],
        emission_control=dict(
            limit_basis="operator_declared_limit",
            reference_o2_pct=6.0,
            so2_conversion_rate=0.85,
            fgd_efficiency_pct=98.9,
            dry_flue_gas_nm3_per_kg=5.5,
            limit_so2_mg_nm3=35.0,
            assumption_evidence="模拟#1炉BMCR干烟气量与超低排放限值",
        ),
    )
    resp = api.client.post("/api/blends/compare", headers=api.headers, json=declared_body)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["plan_a"]["feasible"] is True
    assert data["plan_a"]["emission"] == dict(
        reference_o2_pct=6.0,
        unabated_so2_mg_nm3=3090.91,
        emitted_so2_mg_nm3=34.0,
        limit_so2_mg_nm3=35.0,
        margin_mg_nm3=1.0,
    )
    assert data["plan_b"]["feasible"] is False
    assert data["plan_b"]["reasons"] == ["预计净烟气SO2超排放限值"]
    assert data["plan_b"]["emission"]["emitted_so2_mg_nm3"] == 40.8

    # 关联环保监测服务标准：未配置时返回 503
    service_body = {
        **declared_body,
        "emission_control": dict(
            limit_basis="emission_service_standard",
            reference_o2_pct=6.0,
            so2_conversion_rate=0.85,
            fgd_efficiency_pct=98.9,
            dry_flue_gas_nm3_per_kg=5.5,
            standard_code="ULTRA-LOW-COAL",
            assumption_evidence="引用环保监测系统现行超低排放标准",
        ),
    }
    assert api.client.post("/api/blends/compare", headers=api.headers, json=service_body).status_code == 503

    monkeypatch.setattr(settings, "EMISSION_MONITORING_URL", "https://emission.example")
    monkeypatch.setattr(settings, "EMISSION_READ_TOKEN", "emission-token")
    monkeypatch.setattr(settings, "EMISSION_SOURCE_INSTANCE", "emission-sim")

    standards = [
        dict(
            id=1,
            code="ULTRA-LOW-COAL",
            name="燃煤超低排放（模拟）",
            standard_type="ULTRA_LOW",
            limit_so2=35.0,
            reference_o2=6.0,
            is_active=True,
        )
    ]

    def fake_get(client, url, params=None):
        assert client.headers.get("Authorization") == "Bearer emission-token"
        assert params == {"is_active": "true"}
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": standards})

    monkeypatch.setattr(httpx.Client, "get", fake_get)
    ok = api.client.post("/api/blends/compare", headers=api.headers, json=service_body)
    assert ok.status_code == 200, ok.text
    ok_data = ok.json()["data"]
    assert ok_data["emission_standard"]["emission_source_instance"] == "emission-sim"
    assert ok_data["plan_a"]["feasible"] is True and ok_data["plan_b"]["feasible"] is False

    # 若误引用燃机 15% 基准氧标准，必须 409 拒绝
    standards[0]["reference_o2"] = 15.0
    assert api.client.post("/api/blends/compare", headers=api.headers, json=service_body).status_code == 409

    # 标准不存在 -> 409
    standards.clear()
    assert api.client.post("/api/blends/compare", headers=api.headers, json=service_body).status_code == 409


