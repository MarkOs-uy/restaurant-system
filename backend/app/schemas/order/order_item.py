from decimal import Decimal
from typing import Literal
from uuid import UUID
from pydantic import Field, ConfigDict

from app.models.order_item import OrderItemStatus
from ..base import BaseSchema


class OrderItemCreate(BaseSchema):
    product_id: int
    quantity: int
    notes: str | None = None


class OrderItemStatusUpdate(BaseSchema):
    status: OrderItemStatus


class OrderItemOut(BaseSchema):
    id: int
    product_name: str
    quantity: int
    unit_price: Decimal
    subtotal: Decimal
    status: OrderItemStatus
    notes: str | None = None
    production_mode: Literal["DIGITAL", "TRADITIONAL", "HYBRID"] | None = None
    can_mark_delivered: bool = False


class OrderItemCancel(BaseSchema):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    reason: str = Field(min_length=1, max_length=500)
