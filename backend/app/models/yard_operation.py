"""煤场现场作业记录模型：仅只读引用既有出入库单据，不重复增减库存。"""
from datetime import datetime
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text

from app.database import Base


class YardOperationLog(Base):
    __tablename__ = "yard_operation_logs"

    id = Column(Integer, primary_key=True, index=True)
    operation_no = Column(String(60), unique=True, index=True, nullable=False, comment="作业记录单号(OP-UUID)")
    operation_type = Column(String(30), nullable=False, index=True, comment="作业类型：STACKING/RECLAIMING/PILE_TURNING/COMPACTION")
    yard_id = Column(Integer, ForeignKey("coal_yards.id"), nullable=False, index=True)
    stockin_id = Column(Integer, ForeignKey("stock_ins.id"), nullable=True, index=True, comment="引用的入场单ID")
    stockout_id = Column(Integer, ForeignKey("stock_outs.id"), nullable=True, index=True, comment="引用的出场单ID")
    coal_type = Column(String(50), nullable=False, comment="煤种")
    tonnes_handled = Column(String(32), nullable=False, comment="本次作业搬运/整理吨数(千分吨字符串，不扣减库存)")
    equipment_label = Column(String(80), nullable=True, comment="模拟作业设备标识，如斗轮机编号")
    operator = Column(String(50), nullable=False, comment="作业登记人")
    operated_at = Column(DateTime, nullable=False, index=True, comment="作业时间")
    notes = Column(Text, nullable=True, comment="现场说明")
    payload_hash = Column(String(64), nullable=False, comment="请求指纹，用于幂等校验")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
