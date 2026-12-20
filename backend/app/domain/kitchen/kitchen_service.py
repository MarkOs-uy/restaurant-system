from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, contains_eager

from app.models.user import User
from app.models.order_item import OrderItem, OrderItemStatus
from app.models.product import Product
from app.models.order import Order, OrderStatus
from app.domain.order_item.production import production_product_name

from app.schemas.order.kitchen import KitchenItemOut


class KitchenService:
    """Consulta de ítems visibles en una estación de producción."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_station_items(
        self,
        station_id: int,
        user: User,
    ) -> list[KitchenItemOut]:
        items = (
            self.db.query(OrderItem)
            .join(OrderItem.product)
            .join(OrderItem.order)
            .join(Order.table)
            .options(
                contains_eager(OrderItem.product),
                contains_eager(OrderItem.order).contains_eager(Order.table),
            )
            .filter(
                OrderItem.restaurant_id == user.restaurant_id,
                Order.restaurant_id == user.restaurant_id,
                Product.restaurant_id == user.restaurant_id,
                Order.status.notin_([
                    OrderStatus.CLOSED,
                    OrderStatus.CANCELLED,
                ]),
                OrderItem.status.in_([
                    OrderItemStatus.SENT,
                    OrderItemStatus.IN_PROGRESS,
                ]),
                or_(
                    and_(
                        OrderItem.dispatch_id.is_not(None),
                        OrderItem.production_station_id == station_id,
                        OrderItem.screen_enabled_snapshot.is_(True),
                    ),
                    and_(
                        OrderItem.dispatch_id.is_(None),
                        Product.station_id == station_id,
                    ),
                ),
            )
            .order_by(Order.created_at, OrderItem.id)
            .all()
        )
        return [
            KitchenItemOut(
                item_id=item.id,
                product_name=production_product_name(item),
                quantity=item.quantity,
                status=item.status,
                table_number=item.order.table.number,
                order_id=item.order.id,
                notes=item.notes,
            )
            for item in items
        ]
