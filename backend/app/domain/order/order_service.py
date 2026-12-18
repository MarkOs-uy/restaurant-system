import logging

from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone

from sqlalchemy.orm import (
    Session,
    joinedload,
    selectinload,
)
from sqlalchemy import func

from app.domain.order.order_transitions import (
    is_valid_order_transition,
    is_valid_derived_transition,
)
from app.domain.order.constants import ACTIVE_ORDER_STATUSES

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.domain.events.websocket import WSEvent
from app.domain.cash_register.cash_register_lock import acquire_cash_register_lifecycle_lock
from app.domain.cash_register.money_validation import validate_money_amount
from app.domain.cash_register.cash_register_service import CashRegisterService

from app.services.event_service import EventService

from app.utils.money import money

from app.models.order import Order, OrderStatus
from app.models.order_item import OrderItem, OrderItemStatus
from app.models.product import Product
from app.models.user import UserRole
from app.models.payment import Payment
from app.models.table import Table

from app.schemas.order.order import OrderResponse
from app.schemas.order.order_item import (
    OrderItemCreate,
    OrderItemOut
)
from app.schemas.order.payment import (
    PaymentCreate,
    PaymentOut
)

logger = logging.getLogger("app.domain.order")

class OrderService:

    """
    Servicio encargado de la lógica de negocio relacionada con las ordenes.

    Responsabilidades:
    - Gestionar el ciclo de vida de las órdenes.
    - Validar las reglas de negocio.
    - Acceder a la base de datos mediante SQLAlchemy.
    - Lanzar DomainError cuando una operación no pueda completarse.
    """

    def __init__(self, db: Session) -> None:
        self.db = db
        self.events = EventService(db)

    # -------------------------
    # Obtener ordenes activas
    # -------------------------
    def _get_active_orders(self, restaurant_id: int) -> list[Order]:
        return (
            self.db.query(Order)
            .options(
                joinedload(Order.items).joinedload(OrderItem.product),
                joinedload(Order.payments),
                joinedload(Order.table)
            )
            .filter(Order.restaurant_id == restaurant_id,
                    Order.status.in_(ACTIVE_ORDER_STATUSES))
            .all()
        )

    # -------------------------
    # Obtener orden activa por mesa
    # -------------------------
    
    def _get_active_order(self, restaurant_id: int, table_id: int, for_update: bool = False,) -> Order | None:
        query = (
            self.db.query(Order)
            .filter(
                Order.restaurant_id == restaurant_id,
                Order.table_id == table_id,
                Order.status.in_(ACTIVE_ORDER_STATUSES),
            )
        )
        if for_update:
            query = (query.populate_existing().with_for_update(of=Order))
        return query.one_or_none()


    # -------------------------
    # Calcular totales de la orden
    # -------------------------
    def _calculate_totals(self, order: Order) -> tuple[Decimal, Decimal, Decimal, Decimal]: 
        active_items = [
            item
            for item in order.items
            if item.status != OrderItemStatus.CANCELLED
        ]
        subtotal = sum((item.quantity * item.unit_price for item in active_items), Decimal("0"))
        discount = order.discount or Decimal("0")
        total = max(subtotal - discount, Decimal("0"))
        total_paid = sum((payment.amount for payment in order.payments), Decimal("0"))
        remaining = total - total_paid
        return subtotal, total, total_paid, remaining

    # -------------------------------------------------------
    # Validar el nuevo subtotal antes de reducir una orden
    # -------------------------------------------------------

    def _validate_subtotal_reduction(
        self,
        order: Order,
        new_subtotal: Decimal,
    ) -> None:

        _, _, total_paid, _ = (
            self._calculate_totals(order)
        )

        discount = order.discount or Decimal("0")

        if new_subtotal < Decimal("0"):

            raise DomainError(
                "Invalid order subtotal",
                ErrorCode.INVALID_OPERATION,
            )

        if discount > new_subtotal:

            raise DomainError(
                "Discount would exceed the new subtotal",
                ErrorCode.INVALID_OPERATION,
                context={
                    "order_id": order.id,
                    "discount": money(discount),
                    "new_subtotal": money(new_subtotal),
                },
            )

        new_total = new_subtotal - discount

        if total_paid > new_total:

            raise DomainError(
                "Paid amount would exceed the new order total",
                ErrorCode.INVALID_OPERATION,
                context={
                    "order_id": order.id,
                    "total_paid": money(total_paid),
                    "new_total": money(new_total),
                },
            )

    # -------------------------
    # Calcular estado de la orden basado en estados de los items
    # -------------------------
    def _calculate_order_status(self, order: Order) -> OrderStatus:
        active_items = [
            i for i in order.items
            if i.status != OrderItemStatus.CANCELLED
        ]
        if not active_items:
            if order.status not in (
                OrderStatus.CLOSED,
                OrderStatus.CANCELLED
            ):
                return OrderStatus.CANCELLED
            return order.status
        statuses = [i.status for i in active_items]
        if any(s == OrderItemStatus.IN_PROGRESS for s in statuses):
            return OrderStatus.IN_PROGRESS
        if any(s == OrderItemStatus.SENT for s in statuses):
            return OrderStatus.SENT
        if any(s == OrderItemStatus.PENDING for s in statuses):
            return OrderStatus.OPEN
        if all(
            s in (OrderItemStatus.READY, OrderItemStatus.DELIVERED)
            for s in statuses
        ):
            return OrderStatus.READY
        return order.status

    # -------------------------
    # Cambiar estado de la orden si es diferente al actual
    # -------------------------
    def _set_status(self, order: Order, new_status: OrderStatus) -> bool:
        if order.status == new_status:
            return False
        if not is_valid_order_transition(order.status, new_status):
            raise DomainError(
                "Invalid order status transition",
                ErrorCode.INVALID_TRANSITION,
                context={
                    "from": order.status.value,
                    "to": new_status.value,
                    "order_id": order.id
                }
            )
        order.status = new_status
        return True

    # -------------------------------------------------------
    # Recalcular el estado derivado de los items
    # -------------------------------------------------------

    def _recalculate_status(
        self,
        order: Order,
    ) -> bool:

        new_status = self._calculate_order_status(order)

        if order.status == new_status:
            return False

        if not is_valid_derived_transition(
            order.status,
            new_status,
        ):
            raise DomainError(
                "Invalid derived order status transition",
                ErrorCode.INVALID_TRANSITION,
                context={
                    "order_id": order.id,
                    "from": order.status.value,
                    "to": new_status.value,
                },
            )

        order.status = new_status

        return True


    # -------------------------
    # Obtener orden por id
    # -------------------------
    def get_order(self, order_id: int, restaurant_id: int) -> Order:
        order = (
            self.db.query(Order)
            .options(
                joinedload(Order.items).joinedload(OrderItem.product),
                joinedload(Order.payments),
                joinedload(Order.table)
            )
            .filter(Order.id == order_id, Order.restaurant_id == restaurant_id)
            .first()
        )
        if not order:
            raise DomainError(
                "Orden no encontrada",
                ErrorCode.ORDER_NOT_FOUND
            )
        return order

    # -------------------------------------------------------
    # Obtener y bloquear una orden para modificarla
    # -------------------------------------------------------

    def get_order_for_update(self, order_id: int, restaurant_id: int,) -> Order:

        locked_id = (
            self.db.query(Order.id)
            .filter(
                Order.id == order_id,
                Order.restaurant_id == restaurant_id,
            )
            .with_for_update(of=Order)
            .scalar()
        )

        if locked_id is None:

            raise DomainError(
                "Order not found",
                ErrorCode.ORDER_NOT_FOUND,
                context={
                    "order_id": order_id,
                },
            )

        order = (
            self.db.query(Order)
            .options(
                selectinload(Order.items).joinedload(
                    OrderItem.product
                ),
                selectinload(Order.payments),
                joinedload(Order.table),
            )
            .filter(
                Order.id == locked_id,
                Order.restaurant_id == restaurant_id,
            )
            .populate_existing()
            .one()
        )

        return order

    # -------------------------------------------------------
    # Obtener un item bloqueando primero su orden
    # -------------------------------------------------------

    def get_item_for_update(
        self,
        item_id: int,
        restaurant_id: int,
    ) -> OrderItem:

        order_id = (
            self.db.query(OrderItem.order_id)
            .join(
                Order,
                Order.id == OrderItem.order_id,
            )
            .filter(
                OrderItem.id == item_id,
                OrderItem.restaurant_id == restaurant_id,
                Order.restaurant_id == restaurant_id,
            )
            .scalar()
        )

        if order_id is None:

            raise DomainError(
                "Item not found",
                ErrorCode.ITEM_NOT_FOUND,
                context={
                    "item_id": item_id,
                },
            )

        order = self.get_order_for_update(
            order_id=order_id,
            restaurant_id=restaurant_id,
        )

        item = next(
            (
                candidate
                for candidate in order.items
                if (
                    candidate.id == item_id
                    and candidate.restaurant_id == restaurant_id
                )
            ),
            None,
        )

        if item is None:

            raise DomainError(
                "Item not found",
                ErrorCode.ITEM_NOT_FOUND,
                context={
                    "item_id": item_id,
                },
            )

        return item

    # -------------------------------------------------------------------------------------------------
    # Devolver orden con items, pagos, subtotal, descuento, totales y remanentes
    # -------------------------------------------------------------------------------------------------
    def to_order_response(
        self,
        order: Order
    ) -> OrderResponse:
        subtotal, total, total_paid, remaining = self._calculate_totals(order)
        return OrderResponse(
            id=order.id,
            table_id=order.table_id,
            table_number=order.table.number,
            status=order.status,
            created_at=order.created_at,
            items=[
                OrderItemOut(
                    id=item.id,
                    product_name=(
                        item.product_name_snapshot

                        if item.product_name_snapshot is not None

                        else item.product.name
                    ),
                    quantity=item.quantity,
                    unit_price=money(item.unit_price),
                    subtotal=money(item.quantity * item.unit_price),
                    status=item.status,
                    notes=item.notes
                )
                for item in order.items
            ],
            payments=[
                PaymentOut(
                    id=payment.id,
                    amount=money(payment.amount),
                    method=payment.method
                )
                for payment in order.payments
            ],
            subtotal=money(subtotal),
            discount=money(order.discount or 0),
            total=money(total),
            total_paid=money(total_paid),
            remaining=money(remaining)
        )

    # -------------------------------------------------------------------------------------------------
    # Devolver lista de órdenes activas con items, pagos, subtotal, descuento, totales y remanentes
    # -------------------------------------------------------------------------------------------------
    def to_order_response_list(
        self,
        restaurant_id: int
    ) -> list[OrderResponse]:
        orders = self._get_active_orders(restaurant_id)
        return [
            self.to_order_response(order)
            for order in orders
        ]

    # -------------------------
    # Aplicar descuento a la orden
    # -------------------------
    def apply_discount(self, order: Order, discount: Decimal) -> OrderResponse:
        order = self.get_order_for_update(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
        )
        if order.status == OrderStatus.CLOSED:
            raise DomainError(
                "Cannot apply discount to closed order",
                ErrorCode.ORDER_ALREADY_CLOSED
            )
        if order.status == OrderStatus.CANCELLED:
            raise DomainError(
                "Cannot apply discount to cancelled order",
                ErrorCode.INVALID_OPERATION
            )
        if not discount.is_finite() or discount < Decimal("0"):
            raise DomainError(
                "Discount must be a finite non-negative amount",
                ErrorCode.INVALID_OPERATION,
            )
        discount = discount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        subtotal, _, total_paid, _ = self._calculate_totals(order)
        if discount > subtotal:
            raise DomainError(
                "Discount cannot exceed order subtotal",
                ErrorCode.INVALID_OPERATION,
                context={
                    "discount": money(discount),
                    "subtotal": money(subtotal)
                }
            )
        new_total = subtotal - discount
        if new_total < total_paid:
            raise DomainError(
                "Discount would make paid amount exceed order total",
                ErrorCode.INVALID_OPERATION,
                context={
                    "discount": money(discount),
                    "new_total": money(new_total),
                    "total_paid": money(total_paid)
                }
            )
        logger.info("Descuento aplicado order_id=%s discount=%s", order.id, discount)
        order.discount = discount
        for role in [UserRole.ADMIN, UserRole.WAITER, UserRole.CASHIER]:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ORDER_UPDATED,
                payload={"order_id": order.id},
                target="role",
                target_id=role.value
            )
        self.db.commit()
        self.db.refresh(order)
        return self.to_order_response(order)

    # -------------------------
    # Crear / agregar items
    # -------------------------
    def add_item(self, order: Order, data: OrderItemCreate) -> OrderResponse:
        acquire_cash_register_lifecycle_lock(
            self.db,
            order.restaurant_id,
            exclusive=False,
        )
        order = self.get_order_for_update(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
        )
        if order.status == OrderStatus.CLOSED:
            raise DomainError(
                "Cannot add items to closed order",
                ErrorCode.ORDER_ALREADY_CLOSED
            )
        if order.status == OrderStatus.CANCELLED:
            raise DomainError(
                "Cannot add items to cancelled order",
                ErrorCode.ORDER_ALREADY_CANCELLED
            )
        if data.quantity <= 0:
            raise DomainError(
                "Quantity must be greater than zero",
                ErrorCode.INVALID_OPERATION
            )
        product = (
            self.db.query(Product)
            .filter(
                Product.id == data.product_id,
                Product.restaurant_id == order.restaurant_id,
                Product.active
            )
            .first()
        )
        if not product:
            raise DomainError(
                "Product not found",
                ErrorCode.ITEM_NOT_FOUND,
                context={"product_id": data.product_id}
            )
        
        previous_status = order.status
        notes = (data.notes or "").strip() or None

        existing_item = (
            self.db.query(OrderItem)
            .filter(
                OrderItem.restaurant_id == order.restaurant_id,
                OrderItem.order_id == order.id,
                OrderItem.product_id == product.id,
                OrderItem.status == OrderItemStatus.PENDING,
                OrderItem.notes == notes,
            )
            .first()
        )
        if existing_item:
            existing_item.quantity += data.quantity
            item = existing_item
        else:
            item = OrderItem(
                restaurant_id=order.restaurant_id,
                product=product,
                quantity=data.quantity,
                unit_price=product.price,
                status=OrderItemStatus.PENDING,
                notes=notes,
            )
            order.items.append(item)
        self.db.flush()
        self._recalculate_status(order)
        # =========================
        # 🔔 EVENTOS
        # =========================
        self.events.emit(
            restaurant_id=order.restaurant_id,
            event_type=WSEvent.NEW_ITEM,
            payload={"order_id": order.id},
            target="station",
            target_id=str(product.station_id)
        )
        if order.status != previous_status:
            for role in [UserRole.ADMIN, UserRole.WAITER, UserRole.CASHIER]:
                self.events.emit(
                    restaurant_id=order.restaurant_id,
                    event_type=WSEvent.ORDER_STATUS_CHANGED,
                    payload={"order_id": order.id, "status": order.status.value},
                    target="role",
                    target_id=role.value
                )
        for role in [UserRole.ADMIN, UserRole.WAITER, UserRole.CASHIER]:
            logger.debug("ORDER_UPDATED emit order_id=%s", order.id)
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ORDER_UPDATED,
                payload={"order_id": order.id},
                target="role",
                target_id=role.value
            )
        self.db.commit()
        self.db.refresh(order)
        return self.to_order_response(order)

    # -------------------------
    # Obtener mesa bloqueando para actualizar
    # -------------------------
    def _get_table_for_update(self, restaurant_id: int, table_id: int,) -> Table:
        table = (
            self.db.query(Table)
            .filter(
                Table.id == table_id,
                Table.restaurant_id == restaurant_id,
            )
            .populate_existing()
            .with_for_update(of=Table)
            .one_or_none()
        )
        if table is None:
            raise DomainError(
                "Table not found",
                ErrorCode.TABLE_NOT_FOUND,
                context={
                    "table_id": table_id,
                },
            )
        if not table.active:
            raise DomainError(
                "Cannot add products to an inactive table",
                ErrorCode.INVALID_OPERATION,
                context={
                    "table_id": table_id,
                },
            )
        return table

    # -------------------------
    # Agregar producto a la mesa (crear orden si no existe)
    # -------------------------
    def add_product_to_order(self, restaurant_id: int, table_id: int, data: OrderItemCreate,) -> dict[str, int]:
        acquire_cash_register_lifecycle_lock(self.db, restaurant_id, exclusive=False,)
        # --------------------------------------------------
        # Bloquear la mesa antes de buscar la orden activa.
        # --------------------------------------------------
        table = self._get_table_for_update(restaurant_id=restaurant_id, table_id=table_id,)
        # --------------------------------------------------
        # Buscar y bloquear la orden activa, si existe.
        # --------------------------------------------------
        order = self._get_active_order(restaurant_id=restaurant_id, table_id=table.id, for_update=True,)
        # --------------------------------------------------
        # Crear orden solamente si no existe ninguna activa.
        # --------------------------------------------------
        if order is None:
            order = Order(
                table_id=table.id,
                restaurant_id=restaurant_id,
                status=OrderStatus.OPEN,
            )
            self.db.add(order)
            self.db.flush()
        order_id = order.id

        # --------------------------------------------------
        # Agregar el producto.
        #
        # add_item() realiza el commit de toda la operación:
        # mesa, orden, item y eventos Outbox.
        # --------------------------------------------------
        self.add_item(order=order, data=data,)
        return {"order_id": order_id,}

    # -------------------------
    # Enviar a cocina
    # -------------------------
    def send_to_kitchen(self, order: Order) -> OrderResponse:
        order = self.get_order_for_update(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
        )
        if order.status == OrderStatus.CLOSED:
            raise DomainError("Order is closed", ErrorCode.ORDER_ALREADY_CLOSED)
        
        if order.status == OrderStatus.CANCELLED:
            raise DomainError("Order is cancelled", ErrorCode.ORDER_ALREADY_CANCELLED)
        pending_items = [
            item
            for item in order.items
            if item.status == OrderItemStatus.PENDING
        ]
        if not pending_items:
            raise DomainError(
                "No pending items to send",
                ErrorCode.NOT_PENDING_ITEMS_TO_SEND
            )
        previous_status = order.status

        # --------------------------------------------------
        # Actualizar ítems pendientes
        # --------------------------------------------------
        for item in pending_items:
            item.status = OrderItemStatus.SENT

        self._recalculate_status(order)

        logger.info(
            "Orden enviada a cocina order_id=%s r=%s",
            order.id,
            order.restaurant_id
        )

        # --------------------------------------------------
        # Notificar a las estaciones involucradas
        # --------------------------------------------------
        station_ids = {
            item.product.station_id
            for item in pending_items
        }

        for station_id in station_ids:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ORDER_UPDATED,
                payload={
                    "order_id": order.id
                },
                target="station",
                target_id=str(station_id)
            )

        # --------------------------------------------------
        # Notificar cambio de estado de la orden
        # --------------------------------------------------
        for role in [
            UserRole.ADMIN,
            UserRole.WAITER,
            UserRole.CASHIER,
        ]:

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
        # --------------------------------------------------
        # Un único commit:
        #
        # - cambios de la orden
        # - cambios de los ítems
        # - eventos EventOutbox
        #
        # quedan en la misma transacción.
        # --------------------------------------------------
        self.db.commit()
        self.db.refresh(order)

        return self.to_order_response(order)

    # -------------------------
    # Agregar pago
    # -------------------------
    def add_payment(self, order: Order, data: PaymentCreate) -> Payment:
        restaurant_id = order.restaurant_id
        order_id = order.id
        amount = validate_money_amount(data.amount, field="payment_amount")
        # ---------------------------------------------------
        # Primero bloquear la caja.
        # ---------------------------------------------------
        cash_service = CashRegisterService(self.db)
        cash_register = cash_service.get_open_cash_register(
            restaurant_id,
            for_update=True,
        )
        # ---------------------------------------------------
        # Después bloquear y recargar la orden.
        # ---------------------------------------------------
        order = self.get_order_for_update(
            order_id=order_id,
            restaurant_id=restaurant_id,
        )
        if order.status == OrderStatus.CLOSED:
            raise DomainError(
                "Order already closed",
                ErrorCode.ORDER_ALREADY_CLOSED,
            )
        if order.status == OrderStatus.CANCELLED:
            raise DomainError(
                "Order already cancelled",
                ErrorCode.ORDER_ALREADY_CANCELLED,
            )
        subtotal, total, total_paid, remaining = (self._calculate_totals(order))

        if amount > remaining:
            raise DomainError(
                "Payment exceeds remaining balance",
                ErrorCode.PAYMENT_EXCEEDS_REMAINING,
                context={
                    "amount": money(amount),
                    "remaining": money(remaining)
                }
            )
        logger.info("Pago agregado order_id=%s amount=%s method=%s", order.id, amount, data.method)
        payment = Payment(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
            amount=amount,
            method=data.method,
            cash_register_id=cash_register.id
        )
        self.db.add(payment)
        for role in [UserRole.ADMIN, UserRole.WAITER, UserRole.CASHIER]:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.PAYMENT_ADDED,
                payload={"order_id": order.id, "amount": money(amount), "method": data.method},
                target="role",
                target_id=role.value
            )
        self.events.emit(
            restaurant_id=order.restaurant_id,
            event_type=WSEvent.CASH_REGISTER_UPDATED,
            payload={"order_id": order.id},
            target="role",
            target_id=UserRole.CASHIER.value
        )
        self.db.commit()
        self.db.refresh(payment)
        return payment

    # -------------------------
    # Borrar pago
    # -------------------------
    def delete_payment(self, restaurant_id: int, payment_id: int):
        payment_reference = (
            self.db.query(
                Payment.order_id,
                Payment.cash_register_id,
            )
            .filter(
                Payment.id == payment_id,
                Payment.restaurant_id == restaurant_id,
            )
            .first()
        )
        if payment_reference is None:

            raise DomainError(
                "Pago no encontrado",
                ErrorCode.PAYMENT_NOT_FOUND,
            )
        order_id = payment_reference.order_id
        cash_register_id = payment_reference.cash_register_id
        # Primero bloquear la caja original del pago.
        CashRegisterService(
            self.db
        ).get_cash_register_for_update(
            restaurant_id=restaurant_id,
            cash_register_id=cash_register_id,
        )
        # Después bloquear la orden.
        order = self.get_order_for_update(
            order_id=order_id,
            restaurant_id=restaurant_id,
        )
        # Volver a localizar el pago después de los bloqueos.
        payment = next(
            (
                p for p in order.payments
                if (
                    p.id == payment_id
                    and p.restaurant_id == restaurant_id
                    and p.cash_register_id == cash_register_id
                )
            ),
            None,
        )
        if payment is None:
            raise DomainError(
                "Pago no encontrado",
                ErrorCode.PAYMENT_NOT_FOUND,
            )
        if payment.order.status == OrderStatus.CLOSED:
            raise DomainError(
                "Cannot delete payment from closed order",
                ErrorCode.INVALID_OPERATION
            )
        if payment.order.status == OrderStatus.CANCELLED:
            raise DomainError(
                "Cannot delete payment from cancelled order",
                ErrorCode.INVALID_OPERATION
            )        
        logger.info("Pago eliminado order_id=%s amount=%s method=%s", payment.order_id, payment.amount, payment.method)
        order_id = payment.order_id
        amount = payment.amount
        method = payment.method
        for role in [UserRole.ADMIN, UserRole.WAITER, UserRole.CASHIER]:
            self.events.emit(
                restaurant_id=restaurant_id,
                event_type=WSEvent.PAYMENT_DELETED,
                payload={
                    "order_id": order_id,
                    "amount": money(amount),
                    "method": method
                },
                target="role",
                target_id=role.value
            )
        self.events.emit(
            restaurant_id=restaurant_id,
            event_type=WSEvent.CASH_REGISTER_UPDATED,
            payload={"order_id": order_id},
            target="role",
            target_id=UserRole.CASHIER.value
        )
        self.db.delete(payment)
        self.db.commit()
        return {"deleted": payment_id}

    # -------------------------
    # Cerrar orden
    # -------------------------
    def close_order(self, order: Order) -> OrderResponse:
        order = self.get_order_for_update(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
        )
        if order.status == OrderStatus.CLOSED:
            raise DomainError("La orden ya está cerrada", ErrorCode.ORDER_ALREADY_CLOSED)
        if order.status == OrderStatus.CANCELLED:
            raise DomainError("La orden está cancelada", ErrorCode.ORDER_ALREADY_CANCELLED)
        subtotal, total, total_paid, remaining = self._calculate_totals(order)
        if remaining > 0:
            raise DomainError(
                f"La orden no está paga. Saldo: {remaining:.2f}",
                ErrorCode.ORDER_HAS_REMAINING_BALANCE,
                context={"remaining": money(remaining)}
            )
        active_items = [
            item
            for item in order.items
            if item.status != OrderItemStatus.CANCELLED
        ]

        if not active_items:
            raise DomainError(
                "La orden no tiene items activos",
                ErrorCode.ORDER_EMPTY
            )
        not_delivered = [
            i for i in order.items
            if i.status not in [OrderItemStatus.DELIVERED, OrderItemStatus.CANCELLED]
        ]
        if not_delivered:
            raise DomainError(
                "No se puede cerrar la orden. Hay items no entregados",
                ErrorCode.ORDER_ITEMS_NOT_DELIVERED,
                context={"items": [i.id for i in not_delivered]}
            )
        logger.info("Orden cerrada order_id=%s r=%s total=%s", order.id, order.restaurant_id, total)
        self._set_status(order, OrderStatus.CLOSED)
        order.closed_at = func.now()
        # Emitir evento
        for role in [UserRole.ADMIN, UserRole.WAITER, UserRole.CASHIER]:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ORDER_CLOSED,
                payload={"order_id": order.id},
                target="role",
                target_id=role.value
            )
        self.events.emit(
            restaurant_id=order.restaurant_id,
            event_type=WSEvent.CASH_REGISTER_UPDATED,
            payload={"order_id": order.id},
            target="role",
            target_id=UserRole.CASHIER.value
        )
        self.db.commit()
        self.db.refresh(order)
        return self.to_order_response(order)

    # -------------------------
    # Cancelar orden
    # -------------------------
    def cancel_order(self, order: Order, user_id: int, reason: str) -> OrderResponse:
        reason = reason.strip()
        if not reason:
            raise DomainError(
                "Debe indicar un motivo para cancelar la orden",
                ErrorCode.INVALID_OPERATION,
                context={
                    "order_id": order.id
                }
            )
        order = self.get_order_for_update(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
        )
        # --------------------------------------------------
        # Estados finales
        # --------------------------------------------------
        if order.status == OrderStatus.CLOSED:
            raise DomainError(
                "No se puede cancelar una orden cerrada",
                ErrorCode.ORDER_ALREADY_CLOSED,
                context={
                    "order_id": order.id
                }
            )

        if order.status == OrderStatus.CANCELLED:
            raise DomainError(
                "La orden ya está cancelada",
                ErrorCode.ORDER_ALREADY_CANCELLED,
                context={
                    "order_id": order.id
                }
            )

        # --------------------------------------------------
        # No permitimos cancelar una orden que ya tenga
        # items entregados.
        #
        # Una devolución posterior a la entrega deberá
        # modelarse como otra operación.
        # --------------------------------------------------
        delivered_items = [
            item
            for item in order.items
            if item.status == OrderItemStatus.DELIVERED
        ]

        if delivered_items:
            raise DomainError(
                (
                    "No se puede cancelar la orden porque "
                    "contiene items entregados"
                ),
                ErrorCode.INVALID_OPERATION,
                context={
                    "order_id": order.id,
                    "items": [
                        item.id
                        for item in delivered_items
                    ]
                }
            )

        # --------------------------------------------------
        # Validación financiera
        #
        # La cancelación completa deja el total en cero.
        # Por lo tanto no puede haber pagos registrados.
        # --------------------------------------------------
        _, _, total_paid, _ = (
            self._calculate_totals(order)
        )

        if total_paid > Decimal("0"):
            raise DomainError(
                (
                    "No se puede cancelar la orden mientras "
                    "tenga pagos registrados"
                ),
                ErrorCode.INVALID_OPERATION,
                context={
                    "order_id": order.id,
                    "total_paid": money(total_paid)
                }
            )

        cancelled_at = datetime.now(timezone.utc)

        # --------------------------------------------------
        # Cancelar todos los items activos.
        #
        # En una cancelación completa preservamos también
        # los PENDING porque forman parte del historial
        # de la orden cancelada.
        # --------------------------------------------------
        items_to_cancel = [
            item
            for item in order.items
            if item.status != OrderItemStatus.CANCELLED
        ]

        affected_station_ids = set()

        for item in items_to_cancel:

            item.status = OrderItemStatus.CANCELLED

            item.cancelled_at = cancelled_at
            item.cancelled_by_id = user_id
            item.cancellation_reason = reason

            if item.product.station_id is not None:
                affected_station_ids.add(
                    item.product.station_id
                )

        # --------------------------------------------------
        # Cancelar orden
        # --------------------------------------------------
        previous_status = order.status

        self._set_status(
            order,
            OrderStatus.CANCELLED
        )

        order.cancelled_at = cancelled_at
        order.cancelled_by_id = user_id
        order.cancellation_reason = reason

        logger.info(
            (
                "Orden cancelada "
                "order_id=%s user_id=%s reason=%s"
            ),
            order.id,
            user_id,
            reason
        )

        # ==================================================
        # EVENTOS
        # ==================================================

        # --------------------------------------------------
        # Cocina
        #
        # Un único ORDER_UPDATED por estación es suficiente
        # para que cada estación vuelva a obtener su estado.
        # --------------------------------------------------
        for station_id in affected_station_ids:
            self.events.emit(
                restaurant_id=order.restaurant_id,
                event_type=WSEvent.ORDER_UPDATED,
                payload={
                    "order_id": order.id
                },
                target="station",
                target_id=str(station_id)
            )

        # --------------------------------------------------
        # Salón / administración / caja
        # --------------------------------------------------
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
        # Un único commit:
        #
        # - cancelación de items
        # - cancelación de orden
        # - datos de auditoría
        # - eventos Outbox
        # todo dentro de la misma transacción.
        # --------------------------------------------------
        self.db.commit()
        self.db.refresh(order)
        return self.to_order_response(order)

    # -------------------------
    # Eliminar item de la orden
    # -------------------------
    def delete_order_item(
        self,
        restaurant_id: int,
        order_id: int,
        item_id: int,
    ) -> OrderResponse:
        item = self.get_item_for_update(
            item_id=item_id,
            restaurant_id=restaurant_id,
        )
        if item.order_id != order_id:
            raise DomainError(
                "Item no pertenece a la orden",
                ErrorCode.ITEM_NOT_IN_ORDER,
                context={
                    "item": item_id,
                    "order_id": order_id
                }
            )       
        if item.status != OrderItemStatus.PENDING:
            raise DomainError(
                "El item ya fue enviado a la cocina",
                ErrorCode.ITEM_ALREADY_SENT,
                context={"item": item.id}
            )

        order = item.order
        if order.status == OrderStatus.CLOSED:

            raise DomainError(
                "Order already closed",
                ErrorCode.ORDER_ALREADY_CLOSED,
            )

        if order.status == OrderStatus.CANCELLED:

            raise DomainError(
                "Order already cancelled",
                ErrorCode.ORDER_ALREADY_CANCELLED,
            )
        previous_status = order.status
        subtotal, _, _, _ = self._calculate_totals(order)
        new_subtotal = (subtotal - item.quantity * item.unit_price)
        self._validate_subtotal_reduction(order, new_subtotal,)

        order.items.remove(item)
        self.db.flush()
        self._recalculate_status(order)
        logger.info("Item eliminado order_id=%s item_id=%s", order_id, item_id)

        # 🔔 EVENTO
        if order.status != previous_status:
            for role in [
                UserRole.ADMIN,
                UserRole.WAITER,
                UserRole.CASHIER
            ]:
                self.events.emit(
                    restaurant_id=restaurant_id,
                    event_type=WSEvent.ORDER_STATUS_CHANGED,
                    payload={
                        "order_id": order.id,
                        "status": order.status.value
                    },
                    target="role",
                    target_id=role.value
                )


        for role in [UserRole.ADMIN, UserRole.WAITER, UserRole.CASHIER]:
            self.events.emit(
                restaurant_id=restaurant_id,
                event_type=WSEvent.ORDER_UPDATED,
                payload={"order_id": order_id},
                target="role",
                target_id=role.value
            )
            
        self.db.commit()
        self.db.refresh(order)
        return self.to_order_response(order)
        
    # -------------------------
    # Actualizar cantidad por item de la orden
    # -------------------------
    def update_item_quantity(
        self,
        restaurant_id: int,
        item_id: int,
        quantity: int,
    ) -> OrderResponse:

        item = self.get_item_for_update(
            item_id=item_id,
            restaurant_id=restaurant_id,
        )

        order = item.order

        if order.status == OrderStatus.CLOSED:
            raise DomainError(
                "Order already closed",
                ErrorCode.ORDER_ALREADY_CLOSED,
            )

        if order.status == OrderStatus.CANCELLED:
            raise DomainError(
                "Order already cancelled",
                ErrorCode.ORDER_ALREADY_CANCELLED,
            )

        if item.status != OrderItemStatus.PENDING:
            raise DomainError(
                "Cannot modify item already sent to kitchen",
                ErrorCode.ITEM_ALREADY_SENT,
            )

        if quantity <= 0:
            return self.delete_order_item(
                restaurant_id=restaurant_id,
                order_id=order.id,
                item_id=item.id,
            )

        if quantity < item.quantity:

            subtotal, _, _, _ = (
                self._calculate_totals(order)
            )

            new_subtotal = (
                subtotal
                - item.quantity * item.unit_price
                + quantity * item.unit_price
            )

            self._validate_subtotal_reduction(
                order,
                new_subtotal,
            )

        previous_status = order.status

        item.quantity = quantity

        self._recalculate_status(order)

        for role in (
            UserRole.ADMIN,
            UserRole.WAITER,
            UserRole.CASHIER,
        ):

            self.events.emit(
                restaurant_id=restaurant_id,
                event_type=WSEvent.ORDER_UPDATED,
                payload={
                    "order_id": order.id,
                },
                target="role",
                target_id=role.value,
            )

            if order.status != previous_status:

                self.events.emit(
                    restaurant_id=restaurant_id,
                    event_type=WSEvent.ORDER_STATUS_CHANGED,
                    payload={
                        "order_id": order.id,
                        "status": order.status.value,
                    },
                    target="role",
                    target_id=role.value,
                )

        self.db.flush()

        response = self.to_order_response(order)

        self.db.commit()

        return response
