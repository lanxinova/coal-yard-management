"""Serialize inventory transactions and invalidate pending stocktake baselines."""
from sqlalchemy import Column, ForeignKey, Integer, text
from app.database import Base


class StocktakeBaseline(Base):
    __tablename__ = "stocktake_baselines"
    stocktake_id = Column(Integer, ForeignKey("stocktakes.id"), primary_key=True)
    yard_id = Column(Integer, ForeignKey("coal_yards.id"), nullable=False, index=True)


def lock_inventory(db):
    # Document numbers are allocated across yards, so serialize their allocation too.
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("UPDATE coal_yards SET id = id WHERE 1 = 0"))
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(706059)"))


def invalidate_baselines(db, yard_id):
    db.query(StocktakeBaseline).filter_by(yard_id=yard_id).delete(synchronize_session=False)
