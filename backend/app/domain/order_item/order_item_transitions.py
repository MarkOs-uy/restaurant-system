from app.models.order_item import OrderItemStatus


_ALLOWED_TRANSITIONS = {
    OrderItemStatus.PENDING: [OrderItemStatus.SENT],
    OrderItemStatus.SENT: [
        OrderItemStatus.IN_PROGRESS,
        OrderItemStatus.CANCELLED,
    ],
    OrderItemStatus.IN_PROGRESS: [
        OrderItemStatus.READY,
        OrderItemStatus.CANCELLED,
    ],
    OrderItemStatus.READY: [
        OrderItemStatus.DELIVERED,
        OrderItemStatus.CANCELLED,
    ],
    OrderItemStatus.DELIVERED: [],
    OrderItemStatus.CANCELLED: [],
}


def allowed_transitions(
    status: OrderItemStatus,
    *,
    traditional: bool = False,
) -> list[OrderItemStatus]:
    if traditional and status == OrderItemStatus.SENT:
        return [
            OrderItemStatus.DELIVERED,
            OrderItemStatus.CANCELLED,
        ]

    # Compatibilidad con ítems tradicionales que pudieran haber
    # alcanzado IN_PROGRESS antes de aplicar D1.2-D1.
    if traditional and status == OrderItemStatus.IN_PROGRESS:
        return [
            OrderItemStatus.DELIVERED,
            OrderItemStatus.CANCELLED,
        ]

    return list(_ALLOWED_TRANSITIONS.get(status, []))


def can_transition(
    current: OrderItemStatus,
    new: OrderItemStatus,
    *,
    traditional: bool = False,
) -> bool:
    return new in allowed_transitions(current, traditional=traditional)
