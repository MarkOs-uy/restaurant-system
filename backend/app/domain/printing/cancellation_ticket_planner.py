"""Preparar contracomandas a partir de los despachos originales.

Sólo lectura. El llamador debe haber bloqueado y recargado la orden antes
de preparar la cancelación. No decide estados de la cola, no reserva
impresoras, no encola trabajos, no modifica ítems y no confirma transacciones.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.models.enums import KitchenTicketType
from app.models.order import Order
from app.models.order_dispatch import OrderDispatch
from app.models.order_item import OrderItem, OrderItemStatus
from app.models.print_job import PrintJob
from app.models.user import User, UserRole
from app.schemas.kitchen_ticket import KitchenTicketData, KitchenTicketItem


@dataclass(frozen=True, slots=True)
class PlannedCancellationTicket:
    original_job_id: int
    printer_id: int
    ticket: KitchenTicketData


class CancellationTicketPlanner:
    """Reconstruye un plan independiente del catálogo y configuración actuales."""

    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def _invalid_history(
        order: Order, dispatch_id: int, station_id: int, detail: str,
    ) -> DomainError:
        return DomainError(
            detail,
            code=ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
            context={
                "order_id": order.id,
                "dispatch_id": dispatch_id,
                "station_id": station_id,
            },
        )

    def _original_ticket(
        self, order: Order, dispatch_id: int, station_id: int,
    ) -> tuple[PrintJob, KitchenTicketData]:
        # La relación se obtiene a través del UUID del despacho, no por
        # búsqueda del último trabajo ni por la impresora actual de la estación.
        stmt = (
            select(PrintJob, OrderDispatch.sent_by_id)
            .join(
                OrderDispatch,
                (OrderDispatch.restaurant_id == PrintJob.restaurant_id)
                & (OrderDispatch.order_id == PrintJob.order_id)
                & (OrderDispatch.operation_id == PrintJob.operation_id),
            )
            .where(
                OrderDispatch.id == dispatch_id,
                OrderDispatch.restaurant_id == order.restaurant_id,
                OrderDispatch.order_id == order.id,
                PrintJob.station_id == station_id,
                PrintJob.reprint_of_id.is_(None),
                PrintJob.ticket_type.in_((
                    KitchenTicketType.NEW_ORDER,
                    KitchenTicketType.ADDITION,
                )),
            )
        )
        row = self.db.execute(stmt).one_or_none()
        if row is None:
            raise self._invalid_history(
                order, dispatch_id, station_id,
                "Original print job not found for dispatched item",
            )
        job, dispatched_by_id = row
        try:
            source = KitchenTicketData.model_validate(job.payload)
        except ValidationError as exc:
            raise self._invalid_history(
                order, dispatch_id, station_id,
                "Invalid original print job payload",
            ) from exc

        if (
            source.restaurant_id != order.restaurant_id
            or source.order_id != order.id
            or source.station_id != station_id
            or source.ticket_type != job.ticket_type
            or source.sent_by_id != job.requested_by_id
            or source.sent_by_id != dispatched_by_id
            or len(source.items) != len({item.order_item_id for item in source.items})
        ):
            raise self._invalid_history(
                order, dispatch_id, station_id,
                "Original print job does not match its dispatch",
            )
        return job, source

    def plan(
        self,
        *,
        order: Order,
        actor: User,
        item_ids: Iterable[int],
        reason: str,
        cancelled_at: datetime,
    ) -> tuple[PlannedCancellationTicket, ...]:
        """Preparar un ticket por trabajo original, antes de cambiar los estados.

        PENDING y los históricos digitales sin despacho no requieren papel.
        Para un despacho con impresión habilitada la comanda original debe
        existir y ser coherente; no se sustituye por un destino actual.
        El plan conserva incluso originales no resueltos o descartados:
        decidir el tratamiento de esos estados corresponde al encolador.
        No es una autorización de cancelación ni una prueba de entrega física.
        """
        ids = tuple(item_ids)
        reason = reason.strip()
        if not reason or len(reason) > 500 or len(ids) != len(set(ids)):
            raise DomainError(
                "Invalid cancellation selection or reason",
                code=ErrorCode.INVALID_OPERATION,
            )

        if (
            actor.restaurant_id != order.restaurant_id
            or not actor.active
            or actor.role not in (UserRole.ADMIN, UserRole.WAITER)
        ):
            raise DomainError(
                "Permission denied",
                code=ErrorCode.PERMISSION_DENIED,
            )

        grouped: dict[tuple[int, int], list[OrderItem]] = {}
        by_id = {item.id: item for item in order.items}

        for item_id in sorted(ids):
            item = by_id.get(item_id)
            if (
                item is None
                or item.restaurant_id != order.restaurant_id
                or item.order_id != order.id
            ):
                raise DomainError(
                    "Item not found in order",
                    code=ErrorCode.ITEM_NOT_IN_ORDER,
                )

            if item.status == OrderItemStatus.PENDING:
                continue

            if item.status not in (
                OrderItemStatus.SENT,
                OrderItemStatus.IN_PROGRESS,
                OrderItemStatus.READY,
            ):
                raise DomainError(
                    "Item cannot be included in a cancellation plan",
                    code=ErrorCode.ITEM_INVALID_TRANSITION,
                    context={"item_id": item.id},
                )

            if item.printer_enabled_snapshot is not True:
                continue

            if item.dispatch_id is None or item.production_station_id is None:
                raise DomainError(
                    "Missing historical dispatch for printed item",
                    code=ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
                    context={"item_id": item.id},
                )

            key = (item.dispatch_id, item.production_station_id)
            grouped.setdefault(key, []).append(item)

        result: list[PlannedCancellationTicket] = []
        for (dispatch_id, station_id), items in sorted(grouped.items()):
            job, source = self._original_ticket(order, dispatch_id, station_id)
            original_items = {item.order_item_id: item for item in source.items}
            selected_items: list[KitchenTicketItem] = []

            for item in items:
                original = original_items.get(item.id)
                if (
                    original is None
                    or original.quantity != item.quantity
                    or original.product_name != item.product_name_snapshot
                ):
                    raise self._invalid_history(
                        order, dispatch_id, station_id,
                        "Printed item does not match original ticket",
                    )

                selected_items.append(KitchenTicketItem(
                    order_item_id=original.order_item_id,
                    product_name=original.product_name,
                    quantity=original.quantity,
                    notes=original.notes,
                    cancellation_reason=reason,
                ))

            ticket = KitchenTicketData(
                restaurant_id=source.restaurant_id,
                restaurant_name=source.restaurant_name,
                order_id=source.order_id,
                table_number=source.table_number,
                station_id=source.station_id,
                station_name=source.station_name,
                ticket_type=KitchenTicketType.CANCELLATION,
                sent_at=cancelled_at,
                sent_by_id=actor.id,
                sent_by_username=actor.username,
                items=tuple(selected_items),
            )

            result.append(PlannedCancellationTicket(
                original_job_id=job.id,
                printer_id=job.printer_id,
                ticket=ticket,
            ))

        return tuple(sorted(result, key=lambda entry: entry.original_job_id))
