"""Identidad de cancelaciones y encolado histórico sin commits propios.

La integración de negocio debe llamar prepare(), validar la cancelación,
llamar register() ANTES de modificar estados, aplicar cambios y Outbox,
y confirmar todo junto. Ante fallo debe hacer rollback. No exponer este
servicio directamente como endpoint.
"""
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.domain.printing.cancellation_ticket_planner import CancellationTicketPlanner
from app.domain.printing.print_job_service import PrintJobService
from app.models.enums import KitchenTicketType, PrintJobStatus
from app.models.order import Order, OrderStatus
from app.models.order_cancellation import OrderCancellation
from app.models.order_item import OrderItemStatus
from app.models.print_job import PrintJob
from app.models.printer import Printer
from app.models.user import User, UserRole


@dataclass(frozen=True, slots=True)
class PreparedCancellation:
    order: Order
    actor: User
    operation_id: UUID
    target_item_id: int | None
    reason: str
    existing: OrderCancellation | None

    @property
    def is_replay(self) -> bool:
        return self.existing is not None


class CancellationJobService:
    def __init__(self, db: Session):
        self.db = db

    def prepare(
        self, *, restaurant_id: int, order_id: int, actor_id: int,
        operation_id: UUID, target_item_id: int | None, reason: str,
    ) -> PreparedCancellation:
        # Import local evita el ciclo cuando OrderService integre este servicio.
        from app.domain.order.order_service import OrderService

        reason = reason.strip()
        if not isinstance(operation_id, UUID) or not reason or len(reason) > 500:
            raise DomainError("Invalid cancellation request", ErrorCode.INVALID_OPERATION)
        if target_item_id is not None and target_item_id <= 0:
            raise DomainError("Invalid cancellation item", ErrorCode.INVALID_OPERATION)

        self.db.execute(text(
            "SELECT set_config('lock_timeout', '3000ms', true), "
            "set_config('statement_timeout', '15000ms', true)"
        ))

        # Mismo orden de bloqueos que despacho: UUID -> orden -> usuario.
        # La identidad es propia de las cancelaciones, no la del PrintJob.
        self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"marcha:order-cancellation:{restaurant_id}:{operation_id}"},
        )
        order = OrderService(self.db).get_order_for_update(
            order_id=order_id, restaurant_id=restaurant_id,
        )
        actor = self.db.execute(
            select(User).where(User.restaurant_id == restaurant_id, User.id == actor_id)
            .execution_options(populate_existing=True).with_for_update(read=True, of=User)
        ).scalar_one_or_none()
        if actor is None or not actor.active or actor.role not in (UserRole.ADMIN, UserRole.WAITER):
            raise DomainError("Permission denied", ErrorCode.PERMISSION_DENIED)

        existing = self.db.execute(
            select(OrderCancellation).where(
                OrderCancellation.restaurant_id == restaurant_id,
                OrderCancellation.operation_id == operation_id,
            )
        ).scalar_one_or_none()
        if existing is not None and (
            existing.order_id != order_id or existing.actor_id != actor_id
            or existing.target_item_id != target_item_id or existing.reason != reason
        ):
            raise DomainError(
                "Cancellation operation identifier already used",
                ErrorCode.ORDER_CANCELLATION_IDEMPOTENCY_CONFLICT,
                context={"operation_id": str(operation_id)},
            )

        # Un replay se resuelve antes de comprobar estados terminales de ítems.
        return PreparedCancellation(order, actor, operation_id, target_item_id, reason, existing)

    def register(
        self, prepared: PreparedCancellation, *, cancelled_at: datetime,
    ) -> OrderCancellation:
        """Registrar una operación previamente validada por el dominio.

        No determina si puede cancelarse financieramente la orden. No muta
        ítems ni emite eventos; el llamador debe hacerlo en esta transacción.
        """
        if prepared.existing is not None:
            return prepared.existing
        order, actor = prepared.order, prepared.actor
        if order.status in (OrderStatus.CLOSED, OrderStatus.CANCELLED):
            raise DomainError("Order is final", ErrorCode.INVALID_OPERATION)

        if prepared.target_item_id is None:
            selected = [i for i in order.items if i.status != OrderItemStatus.CANCELLED]
        else:
            selected = [i for i in order.items if i.id == prepared.target_item_id]
            if not selected:
                raise DomainError("Item not in order", ErrorCode.ITEM_NOT_IN_ORDER)
            if selected[0].status == OrderItemStatus.PENDING:
                raise DomainError("Pending item must be removed", ErrorCode.ITEM_INVALID_TRANSITION)

        if cancelled_at.tzinfo is None or cancelled_at.utcoffset() is None:
            raise DomainError("Cancellation timestamp must be aware", ErrorCode.INVALID_OPERATION)

        plans = CancellationTicketPlanner(self.db).plan(
            order=order, actor=actor, item_ids=[i.id for i in selected],
            reason=prepared.reason, cancelled_at=cancelled_at,
        )

        # Bloquear las impresoras históricas antes que cualquier PrintJob.
        # Orden estable para evitar inversión de locks entre cancelaciones.
        printer_ids = sorted({p.printer_id for p in plans})
        printers = {}
        if printer_ids:
            printers = {p.id: p for p in self.db.scalars(
                select(Printer).where(
                    Printer.restaurant_id == order.restaurant_id,
                    Printer.id.in_(printer_ids),
                ).order_by(Printer.id).execution_options(populate_existing=True)
                .with_for_update(of=Printer)
            )}
            if set(printers) != set(printer_ids):
                raise DomainError("Historical printer not found", ErrorCode.PRINTER_NOT_FOUND)

        # Revalidar las referencias bajo los locks compartidos con la cola y
        # administración. No modificar originales, incluso si están pendientes.
        originals = {}
        if plans:
            originals = {j.id: j for j in self.db.scalars(
                select(PrintJob).where(
                    PrintJob.restaurant_id == order.restaurant_id,
                    PrintJob.id.in_([p.original_job_id for p in plans]),
                ).order_by(PrintJob.id).execution_options(populate_existing=True)
                .with_for_update(of=PrintJob)
            )}

        operation = OrderCancellation(
            restaurant_id=order.restaurant_id, order_id=order.id,
            actor_id=actor.id, operation_id=prepared.operation_id,
            target_item_id=prepared.target_item_id, reason=prepared.reason,
            cancelled_at=cancelled_at,
        )
        self.db.add(operation)
        self.db.flush()

        for plan in plans:
            original = originals.get(plan.original_job_id)
            if (
                original is None or original.order_id != order.id
                or original.station_id != plan.ticket.station_id
                or original.printer_id != plan.printer_id
                or original.reprint_of_id is not None
                or original.ticket_type not in (KitchenTicketType.NEW_ORDER, KitchenTicketType.ADDITION)
            ):
                raise DomainError("Invalid cancellation source", ErrorCode.PRINT_JOB_INVALID_PAYLOAD)
            printer = printers[plan.printer_id]
            self.db.add(PrintJob(
                restaurant_id=order.restaurant_id,
                order_id=order.id,
                printer_id=printer.id,
                station_id=original.station_id,
                requested_by_id=actor.id,
                # Identidad propia del hijo: varios originales pueden
                # pertenecer a la misma estación dentro de una cancelación.
                operation_id=uuid4(),
                cancellation_id=operation.id,
                cancellation_of_id=original.id,
                ticket_type=KitchenTicketType.CANCELLATION,
                payload=plan.ticket.model_dump(mode="json"),
                status=PrintJobStatus.PENDING if printer.active else PrintJobStatus.BLOCKED,
                attempts=0,
                max_attempts=PrintJobService.DEFAULT_MAX_ATTEMPTS,
                last_error_code=None if printer.active else ErrorCode.PRINTER_INACTIVE.value,
                last_error=None if printer.active else "Printer is inactive",
            ))
            # Mantener orden de inserción explícito y propagar cualquier error
            # a la transacción de negocio antes de confirmarla.
            self.db.flush()
        return operation
