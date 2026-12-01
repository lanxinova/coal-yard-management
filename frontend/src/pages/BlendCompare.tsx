import { useEffect, useState } from 'react'
import {
  Alert, Button, Card, Col, Descriptions, Divider, Input, InputNumber,
  Row, Select, Space, Switch, Tag, Typography, message,
} from 'antd'
import { PlusOutlined, DeleteOutlined, CalculatorOutlined } from '@ant-design/icons'
import { blendApi, stockInApi } from '../api'
import type {
  BlendBatchQuoteInput, BlendBatchVolatileInput, BlendCompareResponse, BlendPlanEvaluation,
  BlendPortionInput, StockIn,
} from '../types'

const { Title, Text } = Typography

export default function BlendCompare() {
  const [batches, setBatches] = useState<StockIn[]>([])
  const [unit, setUnit] = useState('#1 燃煤机组（模拟）')
  const [minKcal, setMinKcal] = useState<number>(4600)
  const [maxSulfur, setMaxSulfur] = useState<number>(1.2)
  const [enableCost, setEnableCost] = useState(true)
  const [enableEmission, setEnableEmission] = useState(true)
  const [enableCombustion, setEnableCombustion] = useState(true)
  const [fgdEff, setFgdEff] = useState<number>(98.8)
  const [so2Limit, setSo2Limit] = useState<number>(35)
  const [flueGasVol, setFlueGasVol] = useState<number>(5.5)
  const [loadMw, setLoadMw] = useState<number>(260)
  const [capMw, setCapMw] = useState<number>(600)
  const [plannedO2, setPlannedO2] = useState<number>(4.2)
  const [minVdaf, setMinVdaf] = useState<number>(22)
  const [scrEff, setScrEff] = useState<number>(86)
  const [noxLimit, setNoxLimit] = useState<number>(50)
  const [volatiles, setVolatiles] = useState<Record<number, number>>({})
  const [taxScope, setTaxScope] = useState<'tax_included' | 'tax_excluded'>('tax_included')
  const [deliveryScope, setDeliveryScope] = useState<'arrival_plant' | 'departure_port'>('arrival_plant')
  const [maxStdCoalPrice, setMaxStdCoalPrice] = useState<number | null>(880)
  const [planA, setPlanA] = useState<BlendPortionInput[]>([])
  const [planB, setPlanB] = useState<BlendPortionInput[]>([])
  const [quotes, setQuotes] = useState<Record<number, { price: number; evidence: string }>>({})
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<BlendCompareResponse | null>(null)

  useEffect(() => {
    stockInApi.list({ page: 1, page_size: 100, has_remaining: true }).then((res) => {
      const valid = res.data.items.filter((b) => b.remaining_quantity > 0)
      setBatches(valid)
      if (valid.length >= 2) {
        const b1 = valid[0]
        const b2 = valid[1]
        const qty = Math.min(100, Math.floor(Math.min(b1.remaining_quantity, b2.remaining_quantity)))
        const safeQty = qty >= 2 ? qty : 1
        const half = Number((safeQty / 2).toFixed(3))
        setPlanA([{ batch_id: b1.id, tonnes: safeQty }])
        setPlanB([
          { batch_id: b1.id, tonnes: half },
          { batch_id: b2.id, tonnes: Number((safeQty - half).toFixed(3)) },
        ])
        const initQuotes: Record<number, { price: number; evidence: string }> = {}
        const initVols: Record<number, number> = {}
        for (const item of valid) {
          initQuotes[item.id] = {
            price: item.calorific_value && item.calorific_value >= 5000 ? 660 : 520,
            evidence: item.order_no ? `模拟订单 ${item.order_no} 同口径结算` : '模拟含税到厂报价单',
          }
          initVols[item.id] = item.coal_type.includes('贫') || item.coal_type.includes('无烟') ? 16.5 : 31.0
        }
        setQuotes(initQuotes)
        setVolatiles(initVols)
      }
    }).catch(() => {
      message.error('读取可用入场批次失败')
    })
  }, [])

  const usedBatchIds = Array.from(new Set([...planA, ...planB].map((p) => p.batch_id).filter(Boolean)))

  const handleCompare = async () => {
    if (!planA.length || !planB.length) {
      message.warning('请为方案 A 和方案 B 至少各选择一个批次')
      return
    }
    setLoading(true)
    try {
      const quoteList: BlendBatchQuoteInput[] = usedBatchIds.map((id) => ({
        yard_batch_id: id,
        cny_per_tonne: quotes[id]?.price ?? 600,
        price_evidence: quotes[id]?.evidence || '模拟同口径核定单据',
      }))
      const res = await blendApi.compare({
        unit,
        quality_basis: 'operator_confirmed_as_received',
        minimum_kcal_kg: minKcal,
        maximum_sulfur_pct: maxSulfur,
        plan_a: planA,
        plan_b: planB,
        pricing: enableCost
          ? {
              cost_basis: 'operator_confirmed_same_basis',
              tax_scope: taxScope,
              delivery_scope: deliveryScope,
              ...(maxStdCoalPrice != null ? { maximum_std_coal_cny_per_tonne: maxStdCoalPrice } : {}),
              quotes: quoteList,
            }
          : undefined,
        emission_control: enableEmission
          ? {
              limit_basis: 'operator_declared_limit',
              reference_o2_pct: 6.0,
              so2_conversion_rate: 0.85,
              fgd_efficiency_pct: fgdEff,
              dry_flue_gas_nm3_per_kg: flueGasVol,
              limit_so2_mg_nm3: so2Limit,
              assumption_evidence: '模拟6%基准氧BMCR干烟气量与超低排放限值',
            }
          : undefined,
        combustion_control: enableCombustion
          ? {
              volatile_basis: 'operator_declared_vdaf',
              window_basis: 'operator_declared_window',
              nox_limit_basis: 'operator_declared_limit',
              reference_o2_pct: 6.0,
              load_mw: loadMw,
              capacity_mw: capMw,
              planned_flue_o2_pct: plannedO2,
              minimum_vdaf_pct: minVdaf,
              scr_efficiency_pct: scrEff,
              limit_nox_mg_nm3: noxLimit,
              volatile_quotes: usedBatchIds.map((id): BlendBatchVolatileInput => ({
                yard_batch_id: id,
                vdaf_pct: volatiles[id] ?? 28.0,
                volatile_evidence: '模拟批次干燥无灰基挥发分台账',
              })),
              assumption_evidence: '模拟深度调峰稳燃下限与运行氧量—SCR脱硝耦合校核',
            }
          : undefined,
      })
      setResult(res.data)
    } catch (err: unknown) {
      const detail = (err as { detail?: unknown })?.detail
      message.error(typeof detail === 'string' ? detail : '配煤比较校验未通过，请核对等吨数、批次不重复及单价精度')
    } finally {
      setLoading(false)
    }
  }

  const renderPlanEditor = (
    title: string,
    items: BlendPortionInput[],
    setItems: (next: BlendPortionInput[]) => void,
  ) => (
    <Card size="small" title={title}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {items.map((item, idx) => (
          <Space key={idx} style={{ display: 'flex' }} align="baseline">
            <Select
              style={{ width: 280 }}
              value={item.batch_id}
              options={batches.map((b) => ({
                value: b.id,
                label: `${b.stockin_no} (${b.coal_type} · 余${b.remaining_quantity}t · ${b.calorific_value ?? '?'}kcal)`,
              }))}
              onChange={(val) => {
                const next = [...items]
                next[idx] = { ...next[idx], batch_id: val }
                setItems(next)
              }}
            />
            <InputNumber
              min={0.001}
              step={10}
              precision={3}
              addonAfter="吨"
              value={item.tonnes}
              onChange={(val) => {
                if (val == null) return
                const next = [...items]
                next[idx] = { ...next[idx], tonnes: val }
                setItems(next)
              }}
            />
            <Button
              type="text"
              danger
              icon={<DeleteOutlined />}
              disabled={items.length <= 1}
              onClick={() => setItems(items.filter((_, i) => i !== idx))}
            />
          </Space>
        ))}
        <Button
          type="dashed"
          size="small"
          icon={<PlusOutlined />}
          onClick={() => {
            const unused = batches.find((b) => !items.some((i) => i.batch_id === b.id)) || batches[0]
            if (unused) setItems([...items, { batch_id: unused.id, tonnes: 10 }])
          }}
        >
          添加批次
        </Button>
      </Space>
    </Card>
  )

  const renderEvalCard = (label: string, planKey: 'plan_a' | 'plan_b', data: BlendPlanEvaluation) => {
    const isBestStd = result?.cost_comparison?.cheaper_standard_coal_plan === planKey
    return (
      <Card
        title={
          <Space>
            <span>{label}</span>
            <Tag color={data.feasible ? 'success' : 'error'}>
              {data.feasible ? '满足约束' : '不满足约束'}
            </Tag>
            {isBestStd && <Tag color="gold">折合标煤单价更优</Tag>}
          </Space>
        }
      >
        {!data.feasible && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message={data.reasons.join('；')}
          />
        )}
        <Descriptions column={2} size="small" bordered>
          <Descriptions.Item label="方案总吨数">{data.tonnes} t</Descriptions.Item>
          <Descriptions.Item label="加权收到基低位热值">
            {data.kcal_kg != null ? `${data.kcal_kg.toFixed(1)} kcal/kg` : '缺有效数据'}
          </Descriptions.Item>
          <Descriptions.Item label="加权收到基硫分">
            {data.sulfur_pct != null ? `${data.sulfur_pct.toFixed(2)} %` : '缺有效数据'}
          </Descriptions.Item>
          <Descriptions.Item label="折合标准煤量">
            {data.cost ? `${data.cost.standard_coal_tonnes.toFixed(3)} tce` : '—'}
          </Descriptions.Item>
          {data.cost && (
            <>
              <Descriptions.Item label="原煤总成本">
                ¥ {data.cost.total_cost_cny.toFixed(2)}
              </Descriptions.Item>
              <Descriptions.Item label="原煤加权吨价">
                ¥ {data.cost.raw_coal_cny_per_tonne.toFixed(2)} / t
              </Descriptions.Item>
              <Descriptions.Item label="入厂标煤单价（7000 kcal/kg）">
                <Text strong type="success">
                  ¥ {data.cost.standard_coal_cny_per_tonne.toFixed(2)} / tce
                </Text>
              </Descriptions.Item>
              <Descriptions.Item label="单位热值成本">
                ¥ {data.cost.heat_cost_cny_per_gj.toFixed(2)} / GJ
              </Descriptions.Item>
            </>
          )}
          {data.emission && (
            <>
              <Descriptions.Item label="脱硫入口原烟气 SO₂">
                {data.emission.unabated_so2_mg_nm3.toFixed(1)} mg/Nm³
              </Descriptions.Item>
              <Descriptions.Item label={`净烟气 SO₂ (限值 ${data.emission.limit_so2_mg_nm3})`}>
                <Text type={data.emission.margin_mg_nm3 >= 0 ? 'success' : 'danger'} strong>
                  {data.emission.emitted_so2_mg_nm3.toFixed(2)} mg/Nm³（裕度 {data.emission.margin_mg_nm3 >= 0 ? '+' : ''}{data.emission.margin_mg_nm3.toFixed(2)}）
                </Text>
              </Descriptions.Item>
            </>
          )}
          {data.combustion && (
            <>
              <Descriptions.Item label={`混煤 Vdaf (稳燃下限 ${data.combustion.minimum_vdaf_pct}%)`}>
                <Text type={data.combustion.flame_stable ? 'success' : 'danger'} strong>
                  {data.combustion.blend_vdaf_pct.toFixed(2)} %（{data.combustion.load_regime}）
                </Text>
              </Descriptions.Item>
              <Descriptions.Item label={`SCR 出口 NOx (限值 ${data.combustion.limit_nox_mg_nm3})`}>
                <Text type={data.combustion.nox_margin_mg_nm3 >= 0 ? 'success' : 'danger'} strong>
                  {data.combustion.emitted_nox_mg_nm3.toFixed(2)} mg/Nm³（氧量 {data.combustion.planned_flue_o2_pct.toFixed(1)}%）
                </Text>
              </Descriptions.Item>
            </>
          )}
        </Descriptions>
      </Card>
    )
  }

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Card>
        <Title level={4} style={{ marginTop: 0 }}>同库存快照配煤与同口径标煤比价试算</Title>
        <Alert
          type="info"
          showIcon
          message="只读辅助分析（虚构/模拟数据）：一次读取同一库存快照比较等吨数方案，区分原煤吨价（元/t）与折合标准煤单价（元/tce，7000 kcal/kg），不预留或扣减实际库存。"
        />
        <Divider />
        <Row gutter={[16, 16]}>
          <Col xs={24} md={8}>
            <Text type="secondary">目标机组标识</Text>
            <Input value={unit} onChange={(e) => setUnit(e.target.value)} />
          </Col>
          <Col xs={12} md={4}>
            <Text type="secondary">最低热值 (kcal/kg)</Text>
            <InputNumber style={{ width: '100%' }} min={1000} max={9000} value={minKcal} onChange={(v) => v && setMinKcal(v)} />
          </Col>
          <Col xs={12} md={4}>
            <Text type="secondary">硫分上限 (%)</Text>
            <InputNumber style={{ width: '100%' }} min={0} max={10} step={0.1} value={maxSulfur} onChange={(v) => v != null && setMaxSulfur(v)} />
          </Col>
          <Col xs={24} md={8}>
            <Space size="large">
              <Space direction="vertical" size={4}>
                <Text type="secondary">同口径标煤成本</Text>
                <Switch checked={enableCost} onChange={setEnableCost} checkedChildren="开启" unCheckedChildren="关闭" />
              </Space>
              <Space direction="vertical" size={4}>
                <Text type="secondary">净烟气 SO₂ 排放校核</Text>
                <Switch checked={enableEmission} onChange={setEnableEmission} checkedChildren="开启" unCheckedChildren="关闭" />
              </Space>
              <Space direction="vertical" size={4}>
                <Text type="secondary">稳燃与氧量/NOx 耦合</Text>
                <Switch checked={enableCombustion} onChange={setEnableCombustion} checkedChildren="开启" unCheckedChildren="关闭" />
              </Space>
            </Space>
          </Col>
        </Row>

        {enableEmission && (
          <>
            <Divider orientation="left" plain>6% 基准氧烟气脱硫（FGD）SO₂ 排放边界</Divider>
            <Row gutter={[16, 12]}>
              <Col xs={12} md={6}>
                <Text type="secondary">FGD 脱硫效率 (%)</Text>
                <InputNumber style={{ width: '100%' }} min={50} max={99.99} step={0.1} precision={2} value={fgdEff} onChange={(v) => v != null && setFgdEff(v)} />
              </Col>
              <Col xs={12} md={6}>
                <Text type="secondary">净烟气 SO₂ 限值 (mg/Nm³)</Text>
                <InputNumber style={{ width: '100%' }} min={1} max={1000} precision={2} value={so2Limit} onChange={(v) => v != null && setSo2Limit(v)} />
              </Col>
              <Col xs={12} md={6}>
                <Text type="secondary">单位干烟气量 (Nm³/kg煤)</Text>
                <InputNumber style={{ width: '100%' }} min={1} max={30} step={0.1} precision={3} value={flueGasVol} onChange={(v) => v != null && setFlueGasVol(v)} />
              </Col>
            </Row>
          </>
        )}

        {enableCombustion && (
          <>
            <Divider orientation="left" plain>锅炉稳燃干燥无灰基挥发分（Vdaf）与氧量 / SCR 脱硝 NOx 耦合边界</Divider>
            <Row gutter={[16, 12]} style={{ marginBottom: 8 }}>
              <Col xs={12} md={4}>
                <Text type="secondary">负荷 (MW)</Text>
                <InputNumber style={{ width: '100%' }} min={50} max={2000} precision={2} value={loadMw} onChange={(v) => v != null && setLoadMw(v)} />
              </Col>
              <Col xs={12} md={4}>
                <Text type="secondary">额定容量 (MW)</Text>
                <InputNumber style={{ width: '100%' }} min={50} max={2000} precision={2} value={capMw} onChange={(v) => v != null && setCapMw(v)} />
              </Col>
              <Col xs={12} md={4}>
                <Text type="secondary">运行氧量 (%)</Text>
                <InputNumber style={{ width: '100%' }} min={1} max={10} step={0.1} precision={2} value={plannedO2} onChange={(v) => v != null && setPlannedO2(v)} />
              </Col>
              <Col xs={12} md={4}>
                <Text type="secondary">稳燃 Vdaf 下限 (%)</Text>
                <InputNumber style={{ width: '100%' }} min={5} max={50} step={0.5} precision={2} value={minVdaf} onChange={(v) => v != null && setMinVdaf(v)} />
              </Col>
              <Col xs={12} md={4}>
                <Text type="secondary">SCR 脱硝效率 (%)</Text>
                <InputNumber style={{ width: '100%' }} min={0} max={99.99} step={0.5} precision={2} value={scrEff} onChange={(v) => v != null && setScrEff(v)} />
              </Col>
              <Col xs={12} md={4}>
                <Text type="secondary">NOx 限值 (mg/Nm³)</Text>
                <InputNumber style={{ width: '100%' }} min={1} max={500} precision={2} value={noxLimit} onChange={(v) => v != null && setNoxLimit(v)} />
              </Col>
            </Row>
            <Space wrap>
              {usedBatchIds.map((id) => {
                const batch = batches.find((b) => b.id === id)
                return (
                  <InputNumber
                    key={id}
                    min={1}
                    max={80}
                    step={0.5}
                    precision={2}
                    addonBefore={`${batch?.stockin_no || `#${id}`} Vdaf`}
                    addonAfter="%"
                    value={volatiles[id] ?? 28.0}
                    onChange={(v) => v != null && setVolatiles({ ...volatiles, [id]: v })}
                  />
                )
              })}
            </Space>
          </>
        )}

        {enableCost && (
          <>
            <Divider orientation="left" plain>统一结算口径与单价声明</Divider>
            <Row gutter={[16, 12]} style={{ marginBottom: 12 }}>
              <Col xs={12} md={6}>
                <Text type="secondary">税费口径</Text>
                <Select
                  style={{ width: '100%' }}
                  value={taxScope}
                  onChange={setTaxScope}
                  options={[
                    { value: 'tax_included', label: '含税（统一口径）' },
                    { value: 'tax_excluded', label: '不含税（统一口径）' },
                  ]}
                />
              </Col>
              <Col xs={12} md={6}>
                <Text type="secondary">交货口径</Text>
                <Select
                  style={{ width: '100%' }}
                  value={deliveryScope}
                  onChange={setDeliveryScope}
                  options={[
                    { value: 'arrival_plant', label: '到厂一票价' },
                    { value: 'departure_port', label: '发运港/车板价' },
                  ]}
                />
              </Col>
              <Col xs={24} md={6}>
                <Text type="secondary">标煤单价上限 (元/tce，可选)</Text>
                <InputNumber
                  style={{ width: '100%' }}
                  min={1}
                  max={100000}
                  precision={2}
                  value={maxStdCoalPrice}
                  onChange={(v) => setMaxStdCoalPrice(v)}
                />
              </Col>
            </Row>
            <Space direction="vertical" style={{ width: '100%', marginBottom: 12 }}>
              {usedBatchIds.map((id) => {
                const batch = batches.find((b) => b.id === id)
                return (
                  <Row key={id} gutter={12} align="middle">
                    <Col xs={24} md={7}>
                      <Tag color="cyan">{batch?.stockin_no || `#${id}`}</Tag>
                      <Text type="secondary">{batch?.calorific_value ?? '?'} kcal/kg</Text>
                    </Col>
                    <Col xs={12} md={6}>
                      <InputNumber
                        style={{ width: '100%' }}
                        min={0.01}
                        max={100000}
                        precision={2}
                        addonBefore="¥"
                        addonAfter="/吨"
                        value={quotes[id]?.price ?? 600}
                        onChange={(val) => {
                          if (val == null) return
                          setQuotes({ ...quotes, [id]: { price: val, evidence: quotes[id]?.evidence || '模拟结算单' } })
                        }}
                      />
                    </Col>
                    <Col xs={12} md={11}>
                      <Input
                        placeholder="同口径价格依据（如模拟合同/结算单号）"
                        value={quotes[id]?.evidence ?? ''}
                        onChange={(e) =>
                          setQuotes({ ...quotes, [id]: { price: quotes[id]?.price ?? 600, evidence: e.target.value } })
                        }
                      />
                    </Col>
                  </Row>
                )
              })}
            </Space>
          </>
        )}

        <Row gutter={[16, 16]}>
          <Col xs={24} lg={12}>{renderPlanEditor('方案 A（等吨数）', planA, setPlanA)}</Col>
          <Col xs={24} lg={12}>{renderPlanEditor('方案 B（等吨数）', planB, setPlanB)}</Col>
        </Row>

        <div style={{ marginTop: 16 }}>
          <Button type="primary" icon={<CalculatorOutlined />} loading={loading} onClick={handleCompare}>
            执行同快照配煤与比价试算
          </Button>
        </div>
      </Card>

      {result && (
        <>
          {result.cost_comparison &&
            result.cost_comparison.cheaper_total_cost_plan !== 'equal' &&
            result.cost_comparison.cheaper_standard_coal_plan !== 'equal' &&
            result.cost_comparison.cheaper_total_cost_plan !== result.cost_comparison.cheaper_standard_coal_plan && (
              <Alert
                type="warning"
                showIcon
                message="发现“原煤吨价假象”：原煤账面总价更低的方案，因加权热值偏低，折算 7000 kcal/kg 标准煤单价反而更高！"
              />
            )}
          <Row gutter={[16, 16]}>
            <Col xs={24} lg={12}>{renderEvalCard('方案 A 评估结果', 'plan_a', result.plan_a)}</Col>
            <Col xs={24} lg={12}>{renderEvalCard('方案 B 评估结果', 'plan_b', result.plan_b)}</Col>
          </Row>
        </>
      )}
    </Space>
  )
}
