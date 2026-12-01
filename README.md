# 煤堆里的"守夜人" · 发电厂煤场库存管理系统

> 🔥 煤场是电厂最被低估的"高风险资产"——煤堆躺得久了会自燃（露天煤堆 30 天就能"烧"起来）、热值会下降（同样多的煤烧出来电更少）、湿度灰分会变。但现实是：煤是堆出来的、靠人估的、谁先进谁后出经常乱套；账面 5 万吨实际盘出来差 2000 吨没人能解释。

**这套系统把煤场从"目测估堆"升级成"逐笔记账"**：每一车煤入场都按订单号 + 化验数据落批次；出场严格走 **FIFO**（先进先出），避免老煤压在底下烂掉；库龄 15 天黄牌、30 天红牌；煤堆温度三档监控（50/65/80℃）防自燃；大额出场（默认 ≥ 5000 吨）必须主管审批。月底盘点账实有差？按比例缩放调差，不破坏 FIFO 顺序。

> ⚠️ **免责声明**：本系统是 **厂内实物管理工具**，不能替代 ERP 财务存货账，也不能替代 DCS 实时出煤量数据。

---

## ⚡ 30 秒看明白你能用它做什么

| 你是谁 | 它帮你做什么 |
|---|---|
| 👷 煤场操作员 | 入场登记（自动拉订单/化验数据）、出场登记（自动 FIFO 扣减） |
| 🛡️ 煤场主管 | 大额出场审批、盘点审批、堆区检修/停用 |
| 🔥 安全员 | 看 24h 高温测点、煤堆温度趋势、库龄超 30 天的红色批次 |
| 🏭 燃料部主任 | 看库存总量 / 各堆区库龄分布 / 配煤建议榜 |
| 📊 化验室 | 入场化验数据自动同步给堆区，每笔煤都能追溯到化验单 |

---

## ✨ 核心场景

### 📐 多堆区 + 一区一煤种
- 堆区编号 `DQ-NNN`，每个堆区**只放一种煤种**（动力煤 / 长焰煤 / 弱粘煤 / 褐煤……），入场煤种不匹配直接拒
- 容量硬约束：入场量超过 `堆区容量 - 当前库存` 直接阻断
- 状态机：`ACTIVE ⇄ MAINTENANCE → DISABLED`（停用前必须清空库存）

### 📦 入场：自动拉订单 + 化验数据
关联 `order_no` 时自动调用两个兄弟系统：
> 🔗 **集成链路**
> - `GET ${FUEL_PROCUREMENT_URL}/api/integration/order-info?order_no=...` → 拉供应商 / 合同号 / 计划量
> - `GET ${QUALITY_SYSTEM_URL}/api/integration/order-quality-summary?order_no=...` → 拉热值 / 灰分 / 硫分 / 水分
> - 入场成功后回调 `POST ${FUEL_PROCUREMENT_URL}/api/integration/yard-stocked` 通知采购系统"已入煤场"
> - 共享 `INTEGRATION_SECRET`（HTTP header `X-Integration-Token`），未配置 URL 时降级人工录入

### 🚛 出场：严格 FIFO，避免老煤烂底
按 `stocked_at` 升序扣减堆区里 `remaining_quantity > 0` 的批次，扣减明细 JSON 写入 `fifo_breakdown` 字段，每一吨煤都能追溯到具体入场批次。

### 🌡️ 自燃温度三档监控
| 阈值 | 含义 |
|---|---|
| ≥ 50℃ | `WARN` 关注（蓝） |
| ≥ 65℃ | `ALERT` 警告（黄） |
| ≥ 80℃ | `DANGER` 危险（红） |

支持单堆区 7 天温度趋势 + 24h 全场最高测点榜，Dashboard 直接 KPI"24h 高温测点数"。

### 🏆 入煤综合评分 + 配煤建议
> 💡 **评分公式**：
> `base = 热值分(60–95) - 灰分扣(≤10) - 硫分扣(≤8) - 水分扣(≤5)`
> `aging_decay：≤15 天不扣 / 15–30 线性 0–5 / 30–60 线性 5–20 / >60 封顶 -20`
>
> Dashboard 按 (评分 + 库龄权重) 排序给出"配煤优先"榜——告诉值长该烧哪堆煤效益最高。

### 🛂 大额出场审批 + 盘点调差
- 大额出场（默认 ≥ 5000 吨）走 `PENDING_APPROVAL → APPROVED/REJECTED`，主管二次校验库存才执行 FIFO 扣减
- 盘点：实测 vs 账面，通过则按 `actual / book` 比例缩放该堆区**所有有剩余的批次**，不破坏 FIFO 顺序

---

## 🚀 快速开始

```bash
# 后端
cd backend
pip install -r requirements.txt
python seed_data.py                  # 演示数据：5 堆区 + 20 入场 + 15 出场 + 1 待审盘点
uvicorn app.main:app --reload --port 8001

# 前端
cd frontend
npm install
npm run dev                          # http://localhost:5174
```

打开 http://localhost:5174 → 用 `admin / admin123` 登录。

## 🔐 默认账户

| 用户名 | 密码 | 角色 | 主要权限 |
|---|---|---|---|
| `admin` | `admin123` | 管理员 | 全部 |
| `operator` | `operator123` | 操作员 | 堆区登记 / 入场 / 出场 / 盘点录入 |
| `supervisor` | `supervisor123` | 主管 | 大额出场审批 / 盘点审批 / 堆区停用 |
| `viewer` | `viewer123` | 只读 | 仅查看 |

> 🔒 生产部署请务必删掉 seed 用户、改强密码。

---

## 📋 业务规则速查

| 项 | 规则 |
|---|---|
| 堆区入场 | 必须 `ACTIVE` + 煤种一致 + 量 ≤ 剩余容量 |
| 堆区停用 | 库存必须为 0 |
| 库龄黄牌 / 红牌 | 15 天 / 30 天（env `AGING_WARN_DAYS / AGING_DANGER_DAYS` 可调） |
| 温度阈值 | 50 / 65 / 80 ℃（env 可调） |
| 大额出场阈值 | 5000 吨（env `LARGE_STOCKOUT_THRESHOLD` 可调） |
| 编号规则 | 堆区 `DQ-NNN` / 入场 `IN-YYYYMMDD-NNNN` / 出场 `OUT-YYYYMMDD-NNNN` / 盘点 `PD-YYYYMMDD-NNN` |

---

## 🛠️ 技术栈

| 层 | 选型 |
|---|---|
| 后端 | FastAPI · SQLAlchemy · Pydantic v2 · JWT |
| 前端 | React 18 · TypeScript · Ant Design 5 · ECharts · Zustand · Vite |
| 数据 | SQLite（开发）/ PostgreSQL（生产） |
| 端口 | 后端 `8001` / 前端 `5174` |

## 📁 目录结构

```
coal-yard-management/
├── backend/
│   ├── app/
│   │   ├── api/         # auth / yards / stock_in / stock_out / stocktake / temperature / dashboard
│   │   ├── models/      # User / CoalYard / StockIn / StockOut / Stocktake / TemperatureReading / InventorySnapshot
│   │   ├── schemas/
│   │   ├── utils/       # helpers / csv_export / integration_client / coal_score
│   │   ├── config.py
│   │   ├── database.py
│   │   └── main.py
│   └── seed_data.py
└── frontend/
    └── src/
        ├── pages/       # Dashboard / YardList / StockInList / StockOutList / StocktakeList / Temperature / LoginPage
        ├── components/  # Layout
        ├── api/
        ├── stores/
        └── types/
```

---

## 🔗 数智化电厂 12 模块体系中的位置

本项目是 [smart-power-plant](https://github.com/lanxinova/smart-power-plant)（[在线交互演练台](https://lanxinova.github.io/power-plant.html)）中的“煤场库存与配煤比价”模块，是燃料采购、化验、环保与锅炉燃用之间的核心枢纽：

```
coal-transport-monitor（运到厂门口）
        ↓
fuel-procurement（订单履约与单价） + coal-quality-monitor（入厂化验口径） + emission-monitoring（6%基准氧排放标准）
        ↓
*** coal-yard-management（本系统：FIFO + 并发盘点 + 四维配煤比选）***
        ↓
锅炉燃用与能效评估
```

已对接：
| 系统 | 关系 |
|---|---|
| [fuel-procurement](https://github.com/lanxinova/fuel-procurement) | 入场拉订单 + 回调“已入煤场” + 配煤核验订单单价 |
| [coal-quality-monitor](https://github.com/lanxinova/coal-quality-monitor) | 入场拉化验 + 配煤读取唯一入厂化验折算收到基硫分 |
| [emission-monitoring](https://github.com/lanxinova/emission-monitoring) | 配煤核验 6% 基准氧现行超低排放 SO₂ 标准限值 |

---

## 🚧 路线图

- ✅ **v1.0**：堆区 + 入场 + FIFO 出场 + 盘点 + 库龄预警 + 集成 + 角色权限 + CSV 导出
- ✅ **v2.0**：自燃温度监控 + 入煤综合评分配煤建议 + 大额出场审批 + 并发盘点失效保护 + 四维配煤比选（库存/热值/标煤单价/净烟气 SO₂）
- 🚧 **v3.0**：堆形三维可视化（Three.js）+ 移动端现场扫码 + WebSocket 实时温度告警 + 与 DCS 出煤量自动对账

## 📜 项目声明

面向电力信息化与后端架构展示的个人软件原型，全部采用模拟场景与虚构数据。


## 持续维护

[开发与验收说明](docs/MAINTENANCE.md)：自动检查、回归测试与演示边界。

### 配煤方案比较（PP-060）

在 FastAPI 的 /docs 中登录，打开 POST /api/blends/compare。填写机组标识、最低热值（kcal/kg）、最高硫分（%），并为 plan_a、plan_b 分别选择入场批次 ID 和吨数。两方案总吨数须相同。调用人须先核实各批次热值和硫分均为收到基，再填写 quality_basis 为 operator_confirmed_as_received。

系统一次读取两个方案涉及的批次，分别返回加权热值、加权硫分、库存及煤质约束检查结果。缺失质量值会列出批次原因。此预览不预留库存；机组标识用于区分情景，锅炉工况、排放和成本尚未建模。

### 从入厂化验记录比较配煤（PP-060）

配置 QUALITY_SYSTEM_URL、QUALITY_SOURCE_INSTANCE 以及煤质系统只读账户的有效 QUALITY_READ_TOKEN。登录 /docs，使用 POST /api/blends/compare-lab，quality_basis 填 factory_assay。每个入场批次提供一条 links 记录，填写 yard_batch_id、quality_batch_id、test_id 和 mapping_evidence（例如运单与取样单的对应依据）。批次映射由调用人声明；服务端从配置的实例读取并核对入厂化验记录。一个比较最多使用 20 个入场批次。

热值采用 Qnet,ar（kcal/kg）。收到基硫分按同一化验记录中的干基硫分 × (1 − 收到基全水分 / 100) 计算。响应保留源数据、单位、基准及映射依据。缺项、编号冲突或上游异常会中止该次比较。库存一次读取；不同来源批次的化验分别读取。

### 同口径燃料成本与标煤单价比较（PP-060）

前端提供“配煤比价试算”页（`/blend-compare`），后端在 `POST /api/blends/compare` 与 `POST /api/blends/compare-lab` 支持可选 `pricing`（调用人确认各批次处于同一税费 `tax_scope` 与交货口径 `delivery_scope`，逐批提供两位小数 `CNY/t` 单价与依据），并新增 `POST /api/blends/compare-cost` 从已配置的 `FUEL_PROCUREMENT_URL`（附 `PROCUREMENT_SOURCE_INSTANCE` 与 `X-Integration-Token`）核验入场批次绑定的未取消采购订单单价。

系统以精确 `Decimal` 同时计算原煤总成本（元）、原煤加权吨价（元/t）、折合标准煤量（`7000 kcal/kg`，tce）、入厂标煤单价（元/tce）与单位热值成本（元/GJ，`4.1868 kJ/kcal`），支持按标煤单价上限拦截高成本低热值方案。仅作只读辅助算例，不替代财务结算或真实入炉耗用核算。

### 净烟气 SO₂ 折算排放约束与环保标准联动（PP-060）

配煤比较支持可选 `emission_control`，按 `6.0%` 基准氧干烟气物料衡算校核脱硫（FGD）入口与出口 `SO₂` 折算浓度（`mg/Nm³`）：既可由调用人声明限值（`operator_declared_limit`，如超低排放 `35 mg/Nm³`），也可配置 `EMISSION_MONITORING_URL`、`EMISSION_READ_TOKEN`、`EMISSION_SOURCE_INSTANCE` 按标准编码核验现行 `6%` 基准氧排放标准（自动拒绝 `15%` 燃机基准氧或停用标准）。预计出口浓度超限时标记方案不可行。

### 滚动库存预测与防二次扣账煤场作业记录（PP-134）

- `POST /api/forecast/simulate`：按当前账面期初批次库存（同煤种多批次千分吨 `Decimal` 汇总）及调用方输入的模拟到货、模拟日耗推演滚动库存曲线，显式输出模拟假设（`assumptions`）与缺数项（`missing_data`，如缺失煤质指标或未填日耗日期），支持零消耗情景与断档缺口预警，不改动真实库存。
- `POST /api/operations` 与 `GET /api/operations`：登记归垛、取煤上仓、翻堆散热、压实等现场作业记录时强制只读引用既有入场单（`stockin_id`）或已核准出场单（`stockout_id`），校验批次归属与吨数上限，严禁二次扣减或增加账面库存。

### 锅炉稳燃挥发分下限与机组氧量 / SCR 脱硝 NOx 耦合校核（PP-060 / PP-136）

- 配煤比较（`/api/blends/compare`、`/compare-lab`、`/compare-cost`）支持可选 `combustion_control`：支持人工声明或从入厂化验（干燥基挥发分 $V_d$、灰分 $A_d$、全水分 $M_{t,ar}$）精确折算混煤干燥无灰基挥发分 $V_{\text{daf}}$；既可人工声明负荷稳燃窗口，也可配置 `EFFICIENCY_SYSTEM_URL` 读取 `coal-unit-efficiency` 的负荷分区（深度调峰/中低负荷/高负荷）、建议运行氧量区间与稳燃 $V_{\text{daf}}$ 下限，并对接 `emission-monitoring` 的 `6%` 基准氧 `NOx` 超低排放限值，联合校核深度调峰稳燃可行性、过量空气与低挥发分耦合下的炉膛原始 `NOx` 及 SCR 出口 `NOx` 排放裕度。
