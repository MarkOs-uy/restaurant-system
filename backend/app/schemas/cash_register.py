
from datetime import datetime
from decimal import Decimal

from pydantic import Field

from .base import BaseSchema
from app.models.cash_movement import CashMovementType


class CashRegisterOpen(BaseSchema):

    opening_amount: Decimal = Field(
        ge=Decimal("0"),
        max_digits=10,
        decimal_places=2,
        allow_inf_nan=False,
    )


class CashRegisterResponse(BaseSchema):
    id: int
    restaurant_id: int
    opening_amount: Decimal
    closing_amount: Decimal | None
    opened_at: datetime
    closed_at: datetime | None
    is_open: bool
    opened_by_id: int
    closed_by_id: int | None


class CashRegisterSummary(BaseSchema):
    cash_register_id: int
    opened_at: datetime
    total_sales: Decimal
    orders_count: int
    transactions_count: int
    average_ticket: Decimal
    by_method: dict[str, Decimal]


class CashRegisterCloseOut(BaseSchema):
    message: str
    total_sales: Decimal
    orders_count: int
    transactions_count: int
    average_ticket: Decimal
    by_method: dict[str, Decimal]
    opening_amount: Decimal
    closing_amount: Decimal
    cash_in: Decimal
    cash_out: Decimal
    expected_cash: Decimal
    counted_cash: Decimal
    difference: Decimal


class CashRegisterClose(BaseSchema):

    counted_cash: Decimal = Field(
        ge=Decimal("0"),
        max_digits=10,
        decimal_places=2,
        allow_inf_nan=False,
    )


class CashMovementCreate(BaseSchema):

    type: CashMovementType

    amount: Decimal = Field(
        gt=Decimal("0"),
        max_digits=10,
        decimal_places=2,
        allow_inf_nan=False,
    )

    reason: str = Field(
        min_length=1,
        max_length=255,
    )


class CashMovementOut(BaseSchema):
    id: int
    type: CashMovementType
    amount: Decimal
    reason: str | None
    created_at: datetime


class CashRegisterDashboard(BaseSchema):
    cash_register_id: int
    opened_at: datetime
    opening_amount: Decimal
    total_sales: Decimal
    orders_count: int
    transactions_count: int
    average_ticket: Decimal
    by_method: dict[str, Decimal]
    cash_movements: list[CashMovementOut]
    expected_cash: Decimal
