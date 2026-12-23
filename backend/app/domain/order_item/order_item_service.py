import logging

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.order.order_service import OrderService
from app.domain.order_item.order_item_transitions import can_transition
from app.domain.order_item.production import (
    is_traditional,
    production_product_name,
    production_station_id,
    uses_screen,
)
from app.domain.errors.base import DomainError
from app.domain.printing.cancellation_job_service import CancellationJobService
from app.domain.printing.cancellation_transaction import cancellation_transaction
from app.domain.errors.error_codes import ErrorCode
from app.domain.events.websocket import WSEvent

from app.services.event_service import EventService

from app.models.order_item import OrderItem, OrderItemStatus
from app.models.user import User, UserRole
from app.models.order import Order, OrderStatus

from app.schemas.order.order import OrderResponse

logger = logging.getLogger("app.domain.order_item")

class OrderItemService:

    """
    Servicio encargado de la lógica de negocio relacionada con los items de las ordenes.

    Responsabilidades:
    - Gestionar el ciclo de vida de las items.
    - Validar las reglas de negocio.
    - Acceder a la base de datos mediante SQLAlchemy.
    - Lanzar DomainError cuando una operación no pueda completarse.
    """

    def __init__(self, db: Session) -> None:
        self.db = db
        self.events = EventService(db)

    # -------------------------
    # Obtener item
    # -------------------------
    def _get_item(self, item_id: int, restaurant_id: int) -> OrderItem:
        item = (
            self.db.query(OrderItem)
            .filter(
                OrderItem.id == item_id,
                OrderItem.restaurant_id == restaurant_id
            )
            .first()
        )
        if not item:
            raise DomainError(
                "Item no encontrado",
                ErrorCode.ITEM_NOT_FOUND,
                context={"item_id": item_id})
        return item

    # -----------------------------------------------------------------------------
    # Procesar transición de estado del item y recalcular estado de la orden
    # -----------------------------------------------------------------------------
    def _validate_status_transition(
        self,
        item: OrderItem,
        new_status: OrderItemStatus,
        user: User,
    ) -> None:

        order = item.order

        if order.status == OrderStatus.CLOSED:
            raise DomainError(
                "No se pueden modificar items en una orden cerrada",
                ErrorCode.ORDER_ALREADY_CLOSED,
                context={"order_id": order.id}
            )

        if order.status == OrderStatus.CANCELLED:
            raise DomainError(
                "No se pueden modificar items en una orden cancelada",
                ErrorCode.ORDER_ALREADY_CANCELLED,
                context={"order_id": order.id}
            )

        if (
            new_status == OrderItemStatus.IN_PROGRESS
            and user.role != UserRole.KITCHEN
        ):
            raise DomainError(
                "Sólo COCINA puede comenzar items",
                ErrorCode.ITEM_STATUS_ROLE_FORBIDDEN,
                context={"required_role": "KITCHEN"}
            )

        if (
            new_status == OrderItemStatus.READY
            and user.role != UserRole.KITCHEN
        ):
            raise DomainError(
                "Sólo COCINA puede marcar items como listos",
                ErrorCode.ITEM_STATUS_ROLE_FORBIDDEN,
                context={"required_role": "KITCHEN"}
            )

        if (
            new_status == OrderItemStatus.DELIVERED
            and user.role != UserRole.WAITER
        ):
            raise DomainError(
                "Sólo MOZO puede entregar items",
                ErrorCode.ITEM_STATUS_ROLE_FORBIDDEN,
                context={"required_role": "WAITER"}
            )

        if (
            new_status == OrderItemStatus.CANCELLED
            and user.role not in (
                UserRole.WAITER,
                UserRole.ADMIN
            )
        ):
            raise DomainError(
                "Sólo MOZO o ADMIN puede cancelar items",
                ErrorCode.ITEM_STATUS_ROLE_FORBIDDEN,
                context={
                    "required_roles": [
                        UserRole.WAITER.value,
                        UserRole.ADMIN.value
                    ]
                }
            )

        if not can_transition(
            item.status,
            new_status,
            traditional=is_traditional(item),
        ):
            raise DomainError(
                (
                    f"Transición inválida desde "
                    f"{item.status.value} a {new_status.value}"
                ),
                ErrorCode.ITEM_INVALID_TRANSITION,
                context={
                    "from": item.status.value,
                    "to": new_status.value
                }
            )

    def _process_status_transition(
        self,
        item: OrderItem,
        new_status: OrderItemStatus,
        user: User,
        order_service: OrderService,
    ) -> OrderStatus:
        self._validate_status_transition(item, new_status, user)
        order = item.order
        previous_status = order.status
        item.status = new_status
        order_service._recalculate_status(order)
        return previous_status

    # -------------------------
    # Actualizar estado
    # -------------------------
    def update_status(
        self,
        item_id: int,
        new_status: OrderItemStatus,
        user: User
    ) -> OrderItem:

        if new_status == OrderItemStatus.SENT:

            raise DomainError(
                (
                    "El envío de items a producción debe "
                    "realizarse mediante la operación "
                    "específica de envío a cocina"
                ),
                ErrorCode.INVALID_OPERATION,
                context={
                    "item_id": item_id,
                },
            )

        if new_status == OrderItemStatus.CANCELLED:

            raise DomainError(
                (
                    "La cancelación de items debe "
                    "realizarse mediante la operación "
                    "específica de cancelación"
                ),
                ErrorCode.INVALID_OPERATION,
                context={
                    "item_id": item_id,
                },
            )

        order_service = OrderService(self.db)
        item = order_service.get_item_for_update(
            item_id=item_id,
            restaurant_id=user.restaurant_id,
        )
        order = item.order

        previous_status = (
            self._process_status_transition(
                item,
                new_status,
                user,
                order_service
            )
        )

        # ==================================================
        # EVENTOS
        # ==================================================

        payload = {
            "order_id": order.id,
            "item_id": item.id,
            "status": new_status.value,
            "product": production_product_name(item),
            "quantity": item.quantity,
            "table": order.table.number
        }

        # --------------------------------------------------
        # Cocina
        # --------------------------------------------------
        station_id = production_station_id(item)
        if uses_screen(item) and station_id is not None:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ITEM_STATUS_CHANGED,
                payload=payload,
                target="station",
                target_id=str(station_id),
            )

        # --------------------------------------------------
        # Salón / administración
        # --------------------------------------------------
        for role in [
            UserRole.ADMIN,
            UserRole.WAITER
        ]:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ITEM_STATUS_CHANGED,
                payload=payload,
                target="role",
                target_id=role.value
            )

        # --------------------------------------------------
        # Ítem listo
        # --------------------------------------------------
        if new_status == OrderItemStatus.READY:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ITEM_READY,
                payload={
                    "order_id": order.id,
                    "table": order.table.number,
                    "product": production_product_name(item),
                    "quantity": item.quantity
                },
                target="role",
                target_id=UserRole.WAITER.value
            )

        # --------------------------------------------------
        # Cambio de estado general de la orden
        # --------------------------------------------------
        if order.status != previous_status:
            for role in [
                UserRole.ADMIN,
                UserRole.WAITER
            ]:
                self.events.emit(
                    restaurant_id=order.restaurant_id,
                    event_type=WSEvent.ORDER_STATUS_CHANGED,
                    payload={
                        "order_id": order.id,
                        "status": order.status.value
                    },
                    target="role",
                    target_id=role.value
                )

        # --------------------------------------------------
        # Commit atómico:
        #
        # cambio del dominio + eventos Outbox.
        # --------------------------------------------------
        self.db.commit()
        self.db.refresh(item)
        return item

    # -------------------------
    # Cancelar item
    # -------------------------
    def cancel_item(
        self, item_id: int, reason: str, user: User, *, operation_id: UUID,
    ) -> OrderResponse:
        with cancellation_transaction(self.db, operation_id):
            return self._cancel_item(item_id, reason, user, operation_id)

    def _cancel_item(
        self, item_id: int, reason: str, user: User, operation_id: UUID,
    ) -> OrderResponse:
        order_service = OrderService(self.db)

        # Sólo resolver identidad, SIN tomar lock todavía: UUID -> orden.
        restaurant_id = user.restaurant_id
        order_id = self.db.execute(
            select(OrderItem.order_id)
            .join(Order, Order.id == OrderItem.order_id)
            .where(
                OrderItem.id == item_id,
                OrderItem.restaurant_id == restaurant_id,
                Order.restaurant_id == restaurant_id,
            )
        ).scalar_one_or_none()
        if order_id is None:
            raise DomainError(
                "Item not found", ErrorCode.ITEM_NOT_FOUND,
                context={"item_id": item_id},
            )

        cancellation = CancellationJobService(self.db)
        prepared = cancellation.prepare(
            restaurant_id=restaurant_id,
            order_id=order_id,
            actor_id=user.id,
            operation_id=operation_id,
            target_item_id=item_id,
            reason=reason,
        )
        order = prepared.order
        user = prepared.actor
        reason = prepared.reason

        # El replay precede a las validaciones de estados finales.
        if prepared.is_replay:
            response = order_service.to_order_response(order)
            self.db.commit()
            return response

        # Releer tras el bloqueo: un pendiente pudo eliminarse mientras esperábamos.
        item = next(
            (i for i in order.items
             if i.id == item_id and i.restaurant_id == restaurant_id),
            None,
        )
        if item is None:
            raise DomainError(
                "Item not found", ErrorCode.ITEM_NOT_FOUND,
                context={"item_id": item_id},
            )

        # --------------------------------------------------
        # La tabla de transiciones sigue siendo la fuente
        # de verdad respecto a qué estados pueden cancelarse.
        #
        # PENDING no admite CANCELLED: debe eliminarse.
        # DELIVERED y CANCELLED son estados finales.
        # --------------------------------------------------
        if not can_transition(
            item.status,
            OrderItemStatus.CANCELLED,
            traditional=is_traditional(item),
        ):
            raise DomainError(
                (
                    f"No se puede cancelar un item "
                    f"en estado {item.status.value}"
                ),
                ErrorCode.ITEM_INVALID_TRANSITION,
                context={
                    "item_id": item.id,
                    "from": item.status.value,
                    "to": OrderItemStatus.CANCELLED.value
                }
            )

        # --------------------------------------------------
        # Validación financiera de la cancelación
        # --------------------------------------------------

        subtotal, _, _, _ = (order_service._calculate_totals(order))

        new_subtotal = (subtotal - item.quantity * item.unit_price)

        order_service._validate_subtotal_reduction(order, new_subtotal,)

        # --------------------------------------------------
        # Transición de estado.
        #
        # Acá se validan también:
        # - estado de la orden
        # - rol del usuario
        # - transición del item
        # - nuevo estado general de la orden
        # --------------------------------------------------
        self._validate_status_transition(
            item, OrderItemStatus.CANCELLED, user,
        )
        cancelled_at = datetime.now(timezone.utc)
        cancellation.register(prepared, cancelled_at=cancelled_at)

        previous_order_status = (
            self._process_status_transition(
                item=item,
                new_status=OrderItemStatus.CANCELLED,
                user=user,
                order_service=order_service
            )
        )

        # --------------------------------------------------
        # Auditoría del item
        # --------------------------------------------------
        item.cancelled_at = cancelled_at
        item.cancelled_by_id = user.id
        item.cancellation_reason = reason

        # --------------------------------------------------
        # Si era el último item activo,
        # _calculate_order_status() habrá cancelado también
        # la orden. Registramos su auditoría.
        # --------------------------------------------------
        if (
            previous_order_status != OrderStatus.CANCELLED
            and order.status == OrderStatus.CANCELLED
        ):
            order.cancelled_at = cancelled_at
            order.cancelled_by_id = user.id
            order.cancellation_reason = reason

        logger.info(
            (
                "Item cancelado "
                "order_id=%s item_id=%s "
                "user_id=%s reason=%s"
            ),
            order.id,
            item.id,
            user.id,
            reason
        )

        # ==================================================
        # EVENTOS
        # ==================================================

        payload = {
            "order_id": order.id,
            "item_id": item.id,
            "status": item.status.value,
            "product": production_product_name(item),
            "quantity": item.quantity,
            "table": order.table.number
        }

        # --------------------------------------------------
        # Cocina
        # --------------------------------------------------
        station_id = production_station_id(item)
        if uses_screen(item) and station_id is not None:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ITEM_STATUS_CHANGED,
                payload=payload,
                target="station",
                target_id=str(station_id),
            )

        # --------------------------------------------------
        # Salón / administración / caja
        #
        # Caja también debe enterarse porque la cancelación
        # modifica subtotal, total y saldo de la orden.
        # --------------------------------------------------
        for role in [
            UserRole.ADMIN,
            UserRole.WAITER,
            UserRole.CASHIER
        ]:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ITEM_STATUS_CHANGED,
                payload=payload,
                target="role",
                target_id=role.value
            )

            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ORDER_UPDATED,
                payload={
                    "order_id": order.id
                },
                target="role",
                target_id=role.value
            )

        # --------------------------------------------------
        # Si cambió también el estado general de la orden.
        #
        # Por ejemplo:
        # READY → CANCELLED
        # al cancelar el último item activo.
        # --------------------------------------------------
        if order.status != previous_order_status:
            for role in [
                UserRole.ADMIN,
                UserRole.WAITER,
                UserRole.CASHIER
            ]:
                self.events.emit(
                    restaurant_id=order.restaurant_id,
                    event_type=WSEvent.ORDER_STATUS_CHANGED,
                    payload={
                        "order_id": order.id,
                        "status": order.status.value
                    },
                    target="role",
                    target_id=role.value
                )

        # --------------------------------------------------
        # Un único commit:
        #
        # - cancelación del item
        # - posible cancelación de la orden
        # - auditoría
        # - eventos Outbox
        #
        # todo queda dentro de la misma transacción.
        # --------------------------------------------------
        self.db.flush()
        response = order_service.to_order_response(order)
        self.db.commit()
        return response
