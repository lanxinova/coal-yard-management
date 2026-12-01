# 煤场库存、盘点与配煤 · AI 交接

仓库 `lanxinova/coal-yard-management`，默认分支 `master`，本指南核对的源码提交 `3f90dd29bc96100db3c0f1acbda8fe71d65d0b64`。

## 接手顺序

读取 [AGENTS.md](AGENTS.md)、[README.md](README.md) 和主仓 [AI 导入指南](https://github.com/lanxinova/smart-power-plant/blob/main/AI-IMPORT.md)。开发前对照中央任务台账、目标分支和 Git 状态。复现时按需检出本页固定提交。

## 业务链路

入场 → 出库和剩余量 → 盘点 → 滚动库存预测（标注假设与缺数）与只读引用出入库单的现场作业记录（避免二次扣账） → 同库存快照配煤比较（库存 / 热值 / 标煤单价 / 净烟气 SO₂）。

## 源码入口

- [backend/app/api/stock_in.py](backend/app/api/stock_in.py)
- [backend/app/api/stock_out.py](backend/app/api/stock_out.py)
- [backend/app/api/stocktake.py](backend/app/api/stocktake.py)
- [backend/app/api/forecast_ops.py](backend/app/api/forecast_ops.py)
- [backend/app/services/forecast.py](backend/app/services/forecast.py)
- [backend/app/api/blend.py](backend/app/api/blend.py)
- [backend/app/services/blend_lab.py](backend/app/services/blend_lab.py)
- [backend/app/services/blend_cost.py](backend/app/services/blend_cost.py)
- [backend/app/services/blend_emission.py](backend/app/services/blend_emission.py)
- [backend/app/services/blend_combustion.py](backend/app/services/blend_combustion.py)
- [frontend/src/pages/BlendCompare.tsx](frontend/src/pages/BlendCompare.tsx)

## 改动时优先核查

- 检查库存口径与时间、千分吨精度、旧盘点失效、并发出场和来源幂等。配煤比较共用一次库存读取。
- 化验来源校验批次、化验 ID、单位和基准；成本比较校验统一税费/交货口径、两位小数单价、采购订单状态及 `7000 kcal/kg` 标煤折算；排放校核校验 `6%` 基准氧、硫转化率、FGD 效率与环保标准来源。锅炉稳燃/NOx 动态寻优见中央台账 PP-060。

## 局部回归

按仓内 README 和 [CI 配置](.github/workflows/quality.yml) 安装依赖。建议先在新终端复跑任务相关用例，再按 CI 扩大验证范围。

```bash
cd backend
python -m pytest -q tests/test_blend.py tests/test_blend_combustion.py tests/test_stockout_evidence.py tests/test_yard_quantity.py tests/test_forecast_and_operations.py
```

界面改动在 `frontend/` 运行 `npm ci && npm run build`。交接时保存实际 SHA、复跑结果与未覆盖边界。演示和验证使用虚构数据。
