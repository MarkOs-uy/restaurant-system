"""Proyección del canal de producción fijado al despachar el ítem."""
from typing import Literal

from app.models.order_item import OrderItem, OrderItemStatus
from app.models.order import OrderStatus
from app.domain.order_item.order_item_transitions import can_transition


ProductionMode = Literal["DIGITAL", "TRADITIONAL", "HYBRID"]


def production_mode(item: OrderItem) -> ProductionMode | None:
    if item.dispatch_id is None:
        return None
    if item.screen_enabled_snapshot is True:
        return "HYBRID" if item.printer_enabled_snapshot is True else "DIGITAL"
    if (
        item.screen_enabled_snapshot is False
        and item.printer_enabled_snapshot is True
    ):
        return "TRADITIONAL"
    return None


def is_traditional(item: OrderItem) -> bool:
    return production_mode(item) == "TRADITIONAL"


def uses_screen(item: OrderItem) -> bool:
    # Los históricos sin despacho conservan el flujo digital anterior.
    return item.dispatch_id is None or item.screen_enabled_snapshot is True


def production_station_id(item: OrderItem) -> int | None:
    if item.dispatch_id is not None:
        return item.production_station_id
    return item.product.station_id


def production_product_name(item: OrderItem) -> str:
    if item.dispatch_id is not None:
        return item.product_name_snapshot
    return item.product.name


def can_mark_delivered(item: OrderItem, order_status: OrderStatus) -> bool:
    """Elegibilidad de estado, no autorización del usuario ni prueba de impresión."""
    if order_status in (OrderStatus.CLOSED, OrderStatus.CANCELLED):
        return False
    return can_transition(
        item.status,
        OrderItemStatus.DELIVERED,
        traditional=is_traditional(item),
    )
