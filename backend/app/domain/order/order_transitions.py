# app/domain/order_transitions.py

from app.models.order import OrderStatus

ORDER_ALLOWED_TRANSITIONS = {

    OrderStatus.DRAFT: [
        OrderStatus.OPEN,
        OrderStatus.CANCELLED
    ],

    OrderStatus.OPEN: [
        OrderStatus.SENT,
        OrderStatus.CANCELLED
    ],

    OrderStatus.SENT: [
        OrderStatus.IN_PROGRESS,
        OrderStatus.READY,
        OrderStatus.CANCELLED
    ],

    OrderStatus.IN_PROGRESS: [
        OrderStatus.SENT,
        OrderStatus.READY,
        OrderStatus.CANCELLED
    ],

    OrderStatus.READY: [
        OrderStatus.OPEN,
        OrderStatus.SENT,
        OrderStatus.CLOSED,
        OrderStatus.CANCELLED
    ],

    OrderStatus.CLOSED: [],

    OrderStatus.CANCELLED: []
}


def is_valid_order_transition(
    current_status: OrderStatus,
    new_status: OrderStatus
) -> bool:
    allowed = ORDER_ALLOWED_TRANSITIONS.get(current_status, [])
    return new_status in allowed

# -------------------------------------------------------
# Estados operativos derivados de los items de una orden
# -------------------------------------------------------

DERIVED_ORDER_STATUSES = frozenset({
    OrderStatus.OPEN,
    OrderStatus.SENT,
    OrderStatus.IN_PROGRESS,
    OrderStatus.READY,
})


def is_valid_derived_transition(
    current_status: OrderStatus,
    new_status: OrderStatus,
) -> bool:

    if current_status in (
        OrderStatus.CLOSED,
        OrderStatus.CANCELLED,
    ):
        return False

    if current_status == OrderStatus.DRAFT:
        return new_status in (
            OrderStatus.OPEN,
            OrderStatus.CANCELLED,
        )

    return (
        current_status in DERIVED_ORDER_STATUSES
        and (
            new_status in DERIVED_ORDER_STATUSES
            or new_status == OrderStatus.CANCELLED
        )
    )