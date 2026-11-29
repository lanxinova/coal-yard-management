from decimal import Decimal, InvalidOperation
from fastapi import HTTPException


def stored_quantity(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number % Decimal('0.001') != 0:
            raise ValueError('库存数量不符合千分吨精度')
        return number
    except (ValueError, InvalidOperation) as exc:
        raise HTTPException(409, "库存明细无效，需先核查") from exc
