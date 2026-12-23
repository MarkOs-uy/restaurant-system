from sqlalchemy import (
    Column, Integer, String, DateTime, Identity, ForeignKey,
    ForeignKeyConstraint, UniqueConstraint, CheckConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from app.db.base_class import Base


class OrderCancellation(Base):
    """Identidad y auditoría inmutable de una operación de cancelación."""
    __tablename__ = "order_cancellations"

    id = Column(Integer, Identity(), primary_key=True)
    restaurant_id = Column(Integer, ForeignKey("restaurants.id"), nullable=False)
    order_id = Column(Integer, nullable=False)
    operation_id = Column(UUID(as_uuid=True), nullable=False)
    actor_id = Column(Integer, nullable=False)
    # NULL identifica cancelación completa; no NULL, cancelación individual.
    target_item_id = Column(Integer, nullable=True)
    reason = Column(String(500), nullable=False)
    cancelled_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("restaurant_id", "operation_id",
                         name="uq_order_cancellation_operation"),
        UniqueConstraint("restaurant_id", "order_id", "id",
                         name="uq_order_cancellation_restaurant_order_id"),
        ForeignKeyConstraint(
            ["restaurant_id", "order_id"],
            ["orders.restaurant_id", "orders.id"],
            name="fk_order_cancellation_order",
        ),
        ForeignKeyConstraint(
            ["restaurant_id", "actor_id"],
            ["users.restaurant_id", "users.id"],
            name="fk_order_cancellation_actor",
        ),
        ForeignKeyConstraint(
            ["restaurant_id", "order_id", "target_item_id"],
            ["order_items.restaurant_id", "order_items.order_id", "order_items.id"],
            name="fk_order_cancellation_item",
        ),
        CheckConstraint("length(btrim(reason)) > 0",
                        name="ck_order_cancellation_reason"),
    )
