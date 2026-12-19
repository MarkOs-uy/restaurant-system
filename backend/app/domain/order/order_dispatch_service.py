import logging

from dataclasses import dataclass

from datetime import datetime, timezone

from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.domain.order.order_service import OrderService
from app.domain.events.websocket import WSEvent
from app.domain.printing.print_job_service import (
    PrintJobService,
)

from app.models.order import Order, OrderStatus
from app.models.order_item import (
    OrderItem,
    OrderItemStatus,
)
from app.models.order_dispatch import OrderDispatch
from app.models.print_job import PrintJob
from app.models.user import User, UserRole
from app.models.product import Product
from app.models.production_station import ProductionStation
from app.models.printer import Printer
from app.models.restaurant import Restaurant
from app.models.enums import KitchenTicketType

from app.services.event_service import EventService

from app.schemas.kitchen_ticket import (
    KitchenTicketData,
    KitchenTicketItem,
)
from app.schemas.order.order import OrderResponse

logger = logging.getLogger(__name__)

# -------------------------------------------------------
# Contexto de una operación de despacho
# -------------------------------------------------------

@dataclass(frozen=True, slots=True)
class PreparedDispatch:

    order: Order

    actor: User

    operation_id: UUID

    pending_items: tuple[OrderItem, ...]

    existing_dispatch: OrderDispatch | None = None

    @property
    def is_replay(self) -> bool:

        return self.existing_dispatch is not None


# -------------------------------------------------------
# Servicio de despacho de órdenes
# -------------------------------------------------------

class OrderDispatchService:

    """
    Servicio encargado de coordinar el despacho
    de productos hacia las estaciones de producción.

    Responsabilidades:

    - Serializar operaciones idempotentes.
    - Bloquear y recuperar la orden.
    - Validar al usuario responsable.
    - Reconocer despachos anteriores.
    - Seleccionar los items pendientes.
    - Registrar el despacho.

    Los bloqueos permanecen adquiridos hasta que
    finalice la transacción.

    Los métodos auxiliares no realizan commits.
    """

    LOCK_TIMEOUT_MS = 3000

    STATEMENT_TIMEOUT_MS = 15000

    def __init__(self, db: Session) -> None:

        self.db = db
        self.orders = OrderService(db)
        self.events = EventService(db)
        self.print_jobs = PrintJobService(db)


    # -------------------------------------------------------
    # Configurar límites de la transacción
    # -------------------------------------------------------

    def _configure_transaction(self) -> None:
        self.db.execute(
            text("""
                SELECT
                    set_config(
                        'lock_timeout',
                        :lock_timeout,
                        true
                    ),
                    set_config(
                        'statement_timeout',
                        :statement_timeout,
                        true
                    )
            """),
            {
                "lock_timeout": (
                    f"{self.LOCK_TIMEOUT_MS}ms"
                ),

                "statement_timeout": (
                    f"{self.STATEMENT_TIMEOUT_MS}ms"
                ),
            },
        )

    # ---------------------------------------------------
    # Bloquear identificador de operación
    # ---------------------------------------------------

    def _lock_operation(
        self,
        restaurant_id: int,
        operation_id: UUID,
    ) -> None:

        key = (
            f"marcha:order-dispatch:"
            f"{restaurant_id}:{operation_id}"
        )

        self.db.execute(
            text("""
                SELECT pg_advisory_xact_lock(
                    hashtextextended(:key, 0)
                )
            """),
            {
                "key": key,
            },
        )

    # ---------------------------------------------------
    # Recuperar y validar usuario responsable
    # ---------------------------------------------------

    def _get_actor(
        self,
        restaurant_id: int,
        actor_id: int,
    ) -> User:

        stmt = (
            select(User)

            .where(
                User.id == actor_id,

                User.restaurant_id
                == restaurant_id,
            )

            .execution_options(
                populate_existing=True,
            )

            .with_for_update(
                read=True,
                of=User,
            )
        )

        actor = self.db.execute(
            stmt
        ).scalar_one_or_none()

        if actor is None:

            raise DomainError(
                "User not found",
                code=ErrorCode.USER_NOT_FOUND,
            )

        if not actor.active:

            raise DomainError(
                "Inactive user",
                code=ErrorCode.USER_INACTIVE,
            )

        if actor.role not in (
            UserRole.ADMIN,
            UserRole.WAITER,
        ):

            raise DomainError(
                "Permission denied",
                code=ErrorCode.PERMISSION_DENIED,
                context={
                    "required_roles": [
                        UserRole.ADMIN.value,
                        UserRole.WAITER.value,
                    ],
                    "user_role": actor.role.value,
                },
            )

        return actor

    # -------------------------------------------------------
    # Recuperar y bloquear los productos del despacho
    # -------------------------------------------------------

    def _lock_products(
        self,
        prepared: PreparedDispatch,
    ) -> dict[int, Product]:

        restaurant_id = prepared.order.restaurant_id

        product_ids = sorted({
            item.product_id
            for item in prepared.pending_items
        })

        products = (
            self.db.query(Product)
            .filter(
                Product.restaurant_id == restaurant_id,
                Product.id.in_(product_ids),
            )
            .order_by(Product.id)
            .populate_existing()
            .with_for_update(
                read=True,
                of=Product,
            )
            .all()
        )

        result = {
            product.id: product
            for product in products
        }

        missing = set(product_ids) - set(result)

        if missing:

            raise DomainError(
                "Product not found",
                ErrorCode.PRODUCT_NOT_FOUND,
                context={
                    "product_ids": sorted(missing),
                },
            )

        return result

    # -------------------------------------------------------
    # Recuperar y bloquear las estaciones involucradas
    # -------------------------------------------------------

    def _lock_stations(
        self,
        restaurant_id: int,
        products: dict[int, Product],
    ) -> dict[int, ProductionStation]:

        station_ids = sorted({
            product.station_id
            for product in products.values()
        })

        stations = (
            self.db.query(ProductionStation)
            .filter(
                ProductionStation.restaurant_id
                == restaurant_id,

                ProductionStation.id.in_(station_ids),
            )
            .order_by(ProductionStation.id)
            .populate_existing()
            .with_for_update(
                of=ProductionStation,
            )
            .all()
        )

        result = {
            station.id: station
            for station in stations
        }

        missing = set(station_ids) - set(result)

        if missing:

            raise DomainError(
                "Station not found",
                ErrorCode.STATION_NOT_FOUND,
                context={
                    "station_ids": sorted(missing),
                },
            )

        for station in stations:

            if not station.active:

                raise DomainError(
                    "Station is inactive",
                    ErrorCode.STATION_NOT_FOUND,
                    context={
                        "station_id": station.id,
                    },
                )

            if not (
                station.screen_enabled
                or station.printer_enabled
            ):

                raise DomainError(
                    "Station has no production channel",
                    ErrorCode.STATION_INVALID_CONFIGURATION,
                    context={
                        "station_id": station.id,
                    },
                )

            if (
                station.printer_enabled
                and station.printer_id is None
            ):

                raise DomainError(
                    "Station requires a printer",
                    ErrorCode.STATION_PRINTER_REQUIRED,
                    context={
                        "station_id": station.id,
                    },
                )

        return result


    # -------------------------------------------------------
    # Bloquear todas las impresoras del despacho
    # -------------------------------------------------------

    def _lock_printers(
        self,
        restaurant_id: int,
        stations: dict[int, ProductionStation],
    ) -> None:

        printer_ids = sorted({
            station.printer_id
            for station in stations.values()
            if station.printer_enabled
            and station.printer_id is not None
        })

        if not printer_ids:

            return

        printers = (
            self.db.query(Printer)
            .filter(
                Printer.restaurant_id == restaurant_id,
                Printer.id.in_(printer_ids),
            )
            .order_by(Printer.id)
            .populate_existing()
            .with_for_update(of=Printer)
            .all()
        )

        found_ids = {
            printer.id
            for printer in printers
        }

        missing = set(printer_ids) - found_ids

        if missing:

            raise DomainError(
                "Printer not found",
                ErrorCode.PRINTER_NOT_FOUND,
                context={
                    "printer_ids": sorted(missing),
                },
            )

    # ---------------------------------------------------
    # Buscar despacho previamente registrado
    # ---------------------------------------------------

    def _find_dispatch(
        self,
        restaurant_id: int,
        operation_id: UUID,
    ) -> OrderDispatch | None:

        stmt = (
            select(OrderDispatch)

            .where(
                OrderDispatch.restaurant_id
                == restaurant_id,

                OrderDispatch.operation_id
                == operation_id,
            )
        )

        return self.db.execute(
            stmt
        ).scalar_one_or_none()

    # ---------------------------------------------------
    # Validar reutilización de una operación
    # ---------------------------------------------------

    @staticmethod
    def _validate_existing_dispatch(
        dispatch: OrderDispatch,
        order_id: int,
        actor_id: int,
    ) -> None:

        if (
            dispatch.order_id != order_id

            or dispatch.sent_by_id != actor_id
        ):

            raise DomainError(
                "Order dispatch idempotency conflict",
                code=(
                    ErrorCode
                    .ORDER_DISPATCH_IDEMPOTENCY_CONFLICT
                ),
                context={
                    "operation_id": str(
                        dispatch.operation_id
                    ),
                },
            )

    # -------------------------------------------------------
    # Estaciones que ya recibieron productos de esta orden
    # -------------------------------------------------------

    @staticmethod
    def _previously_dispatched_stations(
        order: Order,
    ) -> set[int]:

        return {
            item.production_station_id

            for item in order.items

            if item.dispatch_id is not None

            and item.production_station_id is not None
        }


    # ---------------------------------------------------
    # Detectar colisión con trabajos anteriores
    # ---------------------------------------------------

    def _ensure_no_existing_print_jobs(
        self,
        restaurant_id: int,
        operation_id: UUID,
    ) -> None:

        stmt = (
            select(PrintJob.id)

            .where(
                PrintJob.restaurant_id
                == restaurant_id,

                PrintJob.operation_id
                == operation_id,
            )

            .limit(1)
        )

        existing_job_id = self.db.execute(
            stmt
        ).scalar_one_or_none()

        if existing_job_id is not None:

            raise DomainError(
                "Operation identifier already used",
                code=(
                    ErrorCode
                    .ORDER_DISPATCH_IDEMPOTENCY_CONFLICT
                ),
                context={
                    "operation_id": str(operation_id),
                },
            )

    # ---------------------------------------------------
    # Preparar operación de despacho
    # ---------------------------------------------------

    def _prepare_dispatch(
        self,
        restaurant_id: int,
        order_id: int,
        actor_id: int,
        operation_id: UUID,
    ) -> PreparedDispatch:

        # -----------------------------------------------
        # Validar identificador
        # -----------------------------------------------

        if not isinstance(operation_id, UUID):

            raise DomainError(
                "Invalid operation identifier",
                code=ErrorCode.INVALID_OPERATION,
            )

        # -----------------------------------------------
        # Primero bloquear la operación
        # -----------------------------------------------

        self._lock_operation(
            restaurant_id=restaurant_id,
            operation_id=operation_id,
        )

        # -----------------------------------------------
        # Después bloquear y recargar la orden
        # -----------------------------------------------

        order = self.orders.get_order_for_update(
            order_id=order_id,
            restaurant_id=restaurant_id,
        )

        # -----------------------------------------------
        # Validar usuario responsable
        # -----------------------------------------------

        actor = self._get_actor(
            restaurant_id=restaurant_id,
            actor_id=actor_id,
        )

        # -----------------------------------------------
        # Buscar despacho anterior
        # -----------------------------------------------

        existing_dispatch = self._find_dispatch(
            restaurant_id=restaurant_id,
            operation_id=operation_id,
        )

        if existing_dispatch is not None:

            self._validate_existing_dispatch(
                dispatch=existing_dispatch,
                order_id=order.id,
                actor_id=actor.id,
            )

            return PreparedDispatch(
                order=order,
                actor=actor,
                operation_id=operation_id,
                pending_items=(),
                existing_dispatch=existing_dispatch,
            )

        # -----------------------------------------------
        # Impedir reutilización accidental de UUID
        # pertenecientes a trabajos anteriores.
        # -----------------------------------------------

        self._ensure_no_existing_print_jobs(
            restaurant_id=restaurant_id,
            operation_id=operation_id,
        )

        # -----------------------------------------------
        # Validar nueva operación
        # -----------------------------------------------

        if order.status == OrderStatus.CLOSED:

            raise DomainError(
                "Order is closed",
                code=ErrorCode.ORDER_ALREADY_CLOSED,
            )

        if order.status == OrderStatus.CANCELLED:

            raise DomainError(
                "Order is cancelled",
                code=ErrorCode.ORDER_ALREADY_CANCELLED,
            )

        # -----------------------------------------------
        # Seleccionar exclusivamente items pendientes
        # -----------------------------------------------

        pending_items = tuple(
            sorted(
                (
                    item
                    for item in order.items

                    if item.status
                    == OrderItemStatus.PENDING
                ),
                key=lambda item: item.id,
            )
        )

        if not pending_items:

            raise DomainError(
                "No pending items to send",
                code=(
                    ErrorCode
                    .NOT_PENDING_ITEMS_TO_SEND
                ),
            )

        return PreparedDispatch(
            order=order,
            actor=actor,
            operation_id=operation_id,
            pending_items=pending_items,
        )

    # ---------------------------------------------------
    # Registrar un nuevo despacho
    # ---------------------------------------------------

    def _register_dispatch(
        self,
        prepared: PreparedDispatch,
    ) -> OrderDispatch:

        if prepared.is_replay:

            raise RuntimeError(
                "Cannot register an existing dispatch"
            )

        if not prepared.pending_items:

            raise RuntimeError(
                "Cannot register an empty dispatch"
            )

        dispatch = OrderDispatch(
            restaurant_id=(
                prepared.order.restaurant_id
            ),

            order_id=prepared.order.id,

            operation_id=prepared.operation_id,

            sent_by_id=prepared.actor.id,

            sent_at=datetime.now(timezone.utc),
        )

        self.db.add(dispatch)

        self.db.flush()

        return dispatch

    # -------------------------------------------------------
    # Despachar los ítems y conservar sus instantáneas
    # -------------------------------------------------------

    def _apply_dispatch(
        self,
        prepared: PreparedDispatch,
        dispatch: OrderDispatch,
        products: dict[int, Product],
        stations: dict[int, ProductionStation],
    ) -> dict[int, list[OrderItem]]:

        grouped: dict[int, list[OrderItem]] = {}

        for item in prepared.pending_items:

            product = products[item.product_id]

            station = stations[product.station_id]

            product_name = product.name.strip()

            if not product_name:

                raise DomainError(
                    "Product name cannot be empty",
                    ErrorCode.INVALID_PRODUCT_NAME,
                    context={
                        "product_id": product.id,
                    },
                )

            # Identificación del despacho

            item.dispatch_id = dispatch.id

            # Instantáneas históricas

            item.production_station_id = station.id

            item.product_name_snapshot = product_name

            item.screen_enabled_snapshot = (
                station.screen_enabled
            )

            item.printer_enabled_snapshot = (
                station.printer_enabled
            )

            # Transición operativa

            item.status = OrderItemStatus.SENT

            # Agrupación por estación

            grouped.setdefault(
                station.id,
                [],
            ).append(item)

        return grouped

    # -------------------------------------------------------
    # Generar las comandas correspondientes al despacho
    # -------------------------------------------------------

    def _enqueue_print_jobs(
        self,
        prepared: PreparedDispatch,
        dispatch: OrderDispatch,
        grouped: dict[int, list[OrderItem]],
        stations: dict[int, ProductionStation],
        previous_stations: set[int],
    ) -> None:

        order = prepared.order

        actor = prepared.actor

        restaurant_name = (
            self.db.query(Restaurant.name)
            .filter(
                Restaurant.id == order.restaurant_id,
            )
            .scalar()
        )

        if restaurant_name is None:

            raise DomainError(
                "Restaurant not found",
                ErrorCode.NOT_FOUND,
            )

        for station_id in sorted(grouped):

            station = stations[station_id]

            if not station.printer_enabled:

                continue

            ticket_type = (
                KitchenTicketType.ADDITION

                if station_id in previous_stations

                else KitchenTicketType.NEW_ORDER
            )

            ticket = KitchenTicketData(

                restaurant_id=order.restaurant_id,

                restaurant_name=restaurant_name,

                order_id=order.id,

                table_number=order.table.number,

                station_id=station.id,

                station_name=station.name,

                ticket_type=ticket_type,

                sent_at=dispatch.sent_at,

                sent_by_id=actor.id,

                sent_by_username=actor.username,

                items=tuple(

                    KitchenTicketItem(
                        order_item_id=item.id,

                        product_name=item.product_name_snapshot,

                        quantity=item.quantity,

                        notes=item.notes,
                    )

                    for item in grouped[station_id]
                ),
            )

            job = self.print_jobs.enqueue(
                restaurant_id=order.restaurant_id,

                operation_id=dispatch.operation_id,

                ticket=ticket,
            )

            if job is None:

                raise DomainError(
                    "Enabled station did not generate a print job",

                    ErrorCode.STATION_INVALID_CONFIGURATION,

                    context={
                        "station_id": station.id,
                    },
                )

    # -------------------------------------------------------
    # Registrar eventos derivados del despacho
    # -------------------------------------------------------

    def _emit_dispatch_events(
        self,
        order: Order,
        previous_status: OrderStatus,
        grouped: dict[int, list[OrderItem]],
        stations: dict[int, ProductionStation],
    ) -> None:

        # ---------------------------------------------------
        # Notificar únicamente a estaciones con pantalla
        # ---------------------------------------------------

        for station_id in sorted(grouped):

            station = stations[station_id]

            if not station.screen_enabled:

                continue

            self.events.emit(

                restaurant_id=order.restaurant_id,

                event_type=WSEvent.ORDER_UPDATED,

                payload={
                    "order_id": order.id,
                },

                target="station",

                target_id=str(station_id),
            )

        # ---------------------------------------------------
        # Notificar siempre a salón, administración y caja
        # ---------------------------------------------------

        for role in (
            UserRole.ADMIN,
            UserRole.WAITER,
            UserRole.CASHIER,
        ):

            self.events.emit(

                restaurant_id=order.restaurant_id,

                event_type=WSEvent.ORDER_UPDATED,

                payload={
                    "order_id": order.id,
                },

                target="role",

                target_id=role.value,
            )

            if order.status != previous_status:

                self.events.emit(

                    restaurant_id=order.restaurant_id,

                    event_type=WSEvent.ORDER_STATUS_CHANGED,

                    payload={
                        "order_id": order.id,

                        "status": order.status.value,
                    },

                    target="role",

                    target_id=role.value,
                )


    # -------------------------------------------------------
    # Ejecutar un despacho completo de manera atómica
    # -------------------------------------------------------

    def dispatch(
        self,
        *,
        restaurant_id: int,
        order_id: int,
        actor_id: int,
        operation_id: UUID,
    ) -> OrderResponse:

        try:

            self._configure_transaction()

            # -----------------------------------------------
            # 1. Preparar y comprobar idempotencia
            # -----------------------------------------------

            prepared = self._prepare_dispatch(
                restaurant_id=restaurant_id,

                order_id=order_id,

                actor_id=actor_id,

                operation_id=operation_id,
            )

            order = prepared.order

            # -----------------------------------------------
            # 2. Repetición de una operación ya confirmada
            # -----------------------------------------------

            if prepared.is_replay:

                response = self.orders.to_order_response(
                    order
                )

                self.db.commit()

                return response

            # -----------------------------------------------
            # 3. Bloquear recursos de producción
            # -----------------------------------------------

            products = self._lock_products(
                prepared
            )

            stations = self._lock_stations(
                restaurant_id=restaurant_id,

                products=products,
            )

            self._lock_printers(
                restaurant_id=restaurant_id,

                stations=stations,
            )

            # -----------------------------------------------
            # 4. Conservar información previa al despacho
            # -----------------------------------------------

            previous_status = order.status

            previous_stations = (
                self._previously_dispatched_stations(
                    order
                )
            )

            # -----------------------------------------------
            # 5. Registrar despacho
            # -----------------------------------------------

            dispatch = self._register_dispatch(
                prepared
            )

            # -----------------------------------------------
            # 6. Modificar ítems y guardar instantáneas
            # -----------------------------------------------

            grouped = self._apply_dispatch(
                prepared=prepared,

                dispatch=dispatch,

                products=products,

                stations=stations,
            )

            # -----------------------------------------------
            # 7. Recalcular estado general de la orden
            # -----------------------------------------------

            self.orders._recalculate_status(
                order
            )

            self.db.flush()

            # -----------------------------------------------
            # 8. Registrar trabajos de impresión
            # -----------------------------------------------

            self._enqueue_print_jobs(
                prepared=prepared,

                dispatch=dispatch,

                grouped=grouped,

                stations=stations,

                previous_stations=previous_stations,
            )

            # -----------------------------------------------
            # 9. Registrar eventos
            # -----------------------------------------------

            self._emit_dispatch_events(
                order=order,

                previous_status=previous_status,

                grouped=grouped,

                stations=stations,
            )

            # -----------------------------------------------
            # 10. Validar persistencia y construir respuesta
            # -----------------------------------------------

            self.db.flush()

            response = self.orders.to_order_response(
                order
            )

            # -----------------------------------------------
            # 11. ÚNICO COMMIT
            # -----------------------------------------------

            self.db.commit()

            return response

        except DBAPIError as exc:

            self.db.rollback()

            sqlstate = (
                getattr(exc.orig, "pgcode", None)

                or getattr(exc.orig, "sqlstate", None)
            )

            # ---------------------------------------------------
            # Contención y conflictos de concurrencia
            # ---------------------------------------------------

            if sqlstate in (
                "55P03",
                "40P01",
                "40001",
            ):

                logger.warning(
                    (
                        "Order dispatch contention "
                        "restaurant_id=%s order_id=%s "
                        "operation_id=%s sqlstate=%s"
                    ),
                    restaurant_id,
                    order_id,
                    operation_id,
                    sqlstate,
                )

                raise DomainError(
                    "Order dispatch temporarily busy",

                    ErrorCode.ORDER_DISPATCH_BUSY,

                    context={
                        "operation_id": str(operation_id),
                    },
                ) from exc

            # ---------------------------------------------------
            # Sentencia cancelada
            # ---------------------------------------------------

            if sqlstate == "57014":

                logger.warning(
                    (
                        "Order dispatch statement cancelled "
                        "restaurant_id=%s order_id=%s "
                        "operation_id=%s"
                    ),
                    restaurant_id,
                    order_id,
                    operation_id,
                )

                raise DomainError(
                    "Order dispatch statement cancelled",

                    ErrorCode.ORDER_DISPATCH_TIMEOUT,

                    context={
                        "operation_id": str(operation_id),
                    },
                ) from exc

            raise

        except Exception:

            self.db.rollback()

            raise