export interface ApiResponse<T> {
  code: number
  message: string
  data: T
}

export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export type UserRole = 'ADMIN' | 'OPERATOR' | 'SUPERVISOR' | 'VIEWER'

export type YardStatus = 'ACTIVE' | 'MAINTENANCE' | 'DISABLED'

export interface CoalYard {
  id: number
  code: string
  name: string
  designated_coal_type: string
  capacity: number
  location: string | null
  longitude: number | null
  latitude: number | null
  status: YardStatus
  notes: string | null
  created_at: string
  updated_at: string
  current_inventory: number | null
  utilization: number | null
  oldest_in_days: number | null
}

export interface CoalYardDetail extends CoalYard {
  aging_summary: { green: number; yellow: number; red: number }
  batch_count: number
}

export interface StockIn {
  id: number
  stockin_no: string
  yard_id: number
  yard_code: string | null
  yard_name: string | null
  order_no: string | null
  supplier_name: string | null
  contract_no: string | null
  coal_type: string
  quantity: number
  remaining_quantity: number
  calorific_value: number | null
  ash: number | null
  sulfur: number | null
  moisture: number | null
  quality_synced: boolean
  stocked_at: string
  operator: string | null
  transport_mode: string | null
  notes: string | null
  created_at: string
  aging_days: number | null
}

export type StockOutStatus = 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED' | 'COMPLETED'

export interface StockOut {
  id: number
  stockout_no: string
  yard_id: number
  yard_code: string | null
  yard_name: string | null
  coal_type: string
  quantity: number
  destination: string
  purpose: string | null
  delivered_at: string
  operator: string | null
  fifo_breakdown: string | null
  requires_approval: boolean
  status: StockOutStatus
  approver: string | null
  approved_at: string | null
  approval_notes: string | null
  notes: string | null
  created_at: string
}

export type StocktakeStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED'

export interface Stocktake {
  id: number
  stocktake_no: string
  yard_id: number
  yard_code: string | null
  yard_name: string | null
  book_inventory: number
  actual_inventory: number
  diff_quantity: number
  diff_rate: number
  measured_at: string
  measurer: string | null
  method: string | null
  reason: string | null
  status: StocktakeStatus
  approver: string | null
  approved_at: string | null
  approval_notes: string | null
  created_at: string
}

// Dashboard
export interface OverviewData {
  active_yards: number
  total_capacity: number
  total_inventory: number
  utilization: number
  today_in_tons: number
  today_out_tons: number
  pending_stocktakes: number
  aging_danger_tons: number
  hot_spots_24h: number
}

// v2: 温度监控
export type TemperatureSource = 'MANUAL' | 'SENSOR' | 'THERMAL_IMAGE'
export type TempLevel = 'green' | 'warn' | 'alert' | 'danger'

export interface TemperatureReading {
  id: number
  yard_id: number
  yard_code: string | null
  yard_name: string | null
  spot: string
  temperature: number
  source: TemperatureSource
  measured_at: string
  operator: string | null
  notes: string | null
  created_at: string
  level: TempLevel
}

export interface TempTrendItem {
  date: string
  max_temp: number
  avg_temp: number
  min_temp: number
  samples: number
}

// v2: 入煤综合评分 + 配煤建议
export interface ScoreBreakdown {
  calorific_score: number
  ash_penalty: number
  sulfur_penalty: number
  moisture_penalty: number
  base_score: number
  aging_decay: number
  current_score: number
}

export interface StockInDetail extends StockIn {
  score: number
  score_breakdown: ScoreBreakdown
}

export interface BlendingAdviceItem {
  stockin_no: string
  yard_code: string | null
  yard_name: string | null
  coal_type: string
  remaining_quantity: number
  calorific_value: number | null
  aging_days: number
  current_score: number
  base_score: number
  aging_decay: number
  priority: number
}

export interface YardUtilization {
  yard_code: string
  yard_name: string
  coal_type: string
  capacity: number
  inventory: number
  utilization: number
  status: string
}

export interface CoalTypeInventory {
  coal_type: string
  inventory: number
}

export interface InOutTrendItem {
  date: string
  in: number
  out: number
}

export interface AgingAlertItem {
  stockin_no: string
  yard_code: string | null
  yard_name: string | null
  coal_type: string
  supplier_name: string | null
  stocked_at: string
  aging_days: number
  remaining_quantity: number
  level: 'green' | 'yellow' | 'red'
}

export interface InventoryHistoryItem {
  date: string
  inventory: number
}

// 配煤情景与同口径成本比较（PP-060）
export interface BlendPortionInput {
  batch_id: number
  tonnes: number
}

export interface BlendBatchQuoteInput {
  yard_batch_id: number
  cny_per_tonne: number
  price_evidence: string
}

export interface BlendPlanCost {
  total_cost_cny: number
  raw_coal_cny_per_tonne: number
  standard_coal_tonnes: number
  standard_coal_cny_per_tonne: number
  heat_gj: number
  heat_cost_cny_per_gj: number
}

export interface BlendPlanEmission {
  reference_o2_pct: number
  unabated_so2_mg_nm3: number
  emitted_so2_mg_nm3: number
  limit_so2_mg_nm3: number
  margin_mg_nm3: number
}

export interface BlendBatchVolatileInput {
  yard_batch_id: number
  vdaf_pct: number
  volatile_evidence: string
}

export interface BlendPlanCombustion {
  reference_o2_pct: number
  load_regime: 'DEEP_PEAK_SHAVING' | 'PARTIAL_LOAD' | 'HIGH_LOAD'
  blend_vdaf_pct: number
  minimum_vdaf_pct: number
  flame_stable: boolean
  recommended_o2_pct: number
  planned_flue_o2_pct: number
  o2_within_band: boolean
  furnace_raw_nox_mg_nm3: number
  emitted_nox_mg_nm3: number
  limit_nox_mg_nm3: number
  nox_margin_mg_nm3: number
}

export interface BlendPlanEvaluation {
  feasible: boolean
  reasons: string[]
  tonnes: number
  kcal_kg: number | null
  sulfur_pct: number | null
  cost?: BlendPlanCost | null
  emission?: BlendPlanEmission | null
  combustion?: BlendPlanCombustion | null
}

export interface BlendCostComparison {
  currency: string
  tax_scope: 'tax_included' | 'tax_excluded'
  delivery_scope: 'arrival_plant' | 'departure_port'
  standard_coal_kcal_kg: number
  kj_per_kcal: number
  total_cost_diff_cny: number
  raw_coal_diff_cny_per_tonne: number
  standard_coal_diff_cny_per_tonne: number
  heat_cost_diff_cny_per_gj: number
  cheaper_total_cost_plan: 'plan_a' | 'plan_b' | 'equal'
  cheaper_standard_coal_plan: 'plan_a' | 'plan_b' | 'equal'
}

export interface BlendCompareResponse {
  scenario: Record<string, unknown>
  plan_a: BlendPlanEvaluation
  plan_b: BlendPlanEvaluation
  cost_comparison?: BlendCostComparison | null
}

