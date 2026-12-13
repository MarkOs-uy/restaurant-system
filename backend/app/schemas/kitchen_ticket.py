from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    AwareDatetime,
)

from typing import Literal

from app.models.enums import KitchenTicketType


# -------------------------------------------------------
# Instantánea de un producto incluido en una comanda
# -------------------------------------------------------

class KitchenTicketItem(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    order_item_id: int = Field(gt=0)

    product_name: str = Field(min_length=1)

    quantity: int = Field(gt=0)

    notes: str | None = None

    cancellation_reason: str | None = None


# -------------------------------------------------------
# Instantánea completa de una comanda de cocina
# -------------------------------------------------------

class KitchenTicketData(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    schema_version: Literal[1] = 1

    restaurant_id: int = Field(gt=0)

    restaurant_name: str

    order_id: int = Field(gt=0)

    table_number: int

    station_id: int = Field(gt=0)

    station_name: str

    ticket_type: KitchenTicketType

    sent_at: AwareDatetime

    sent_by_id: int = Field(gt=0)

    sent_by_username: str

    items: tuple[KitchenTicketItem, ...] = Field(
        min_length=1
    )