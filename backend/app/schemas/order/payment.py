from decimal import Decimal

from pydantic import Field

from app.models.payment import PaymentMethod
from ..base import BaseSchema


class PaymentCreate(BaseSchema):

    method: PaymentMethod

    amount: Decimal = Field(
        gt=0,
        max_digits=10,
        decimal_places=2,
        allow_inf_nan=False,
    )


class PaymentOut(BaseSchema):
    id: int
    amount: Decimal
    method: PaymentMethod