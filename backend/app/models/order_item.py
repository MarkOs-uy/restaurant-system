from sqlalchemy import (
    Column,
    Integer,
    ForeignKey,
    Numeric,
    String,
    Enum,
    Identity,
    Index,
    DateTime,
    Text,
    Boolean,
    ForeignKeyConstraint,
    CheckConstraint,
    UniqueConstraint
)
from sqlalchemy.orm import relationship
import enum

from app.db.base_class import Base

class OrderItemStatus(str, enum.Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    IN_PROGRESS = "IN_PROGRESS"
    READY = "READY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(
        Integer,
        Identity(),
        primary_key=True
    )

    restaurant_id = Column(
        Integer,
        ForeignKey("restaurants.id"),
        nullable=False,
        index=True
    )

    order_id = Column(
        Integer,
        ForeignKey("orders.id"),
        nullable=False
    )

    product_id = Column(
        Integer,
        ForeignKey("products.id"),
        nullable=False
    )

    quantity = Column(
        Integer,
        nullable=False
    )

    unit_price = Column(
        Numeric(10, 2),
        nullable=False
    )

    status = Column(
        Enum(OrderItemStatus),
        default=OrderItemStatus.PENDING,
        nullable=False
    )

    notes = Column(
        String,
        nullable=True
    )

    # -------------------------------------------------------
    # Información histórica del despacho a producción
    # -------------------------------------------------------

    dispatch_id = Column(
        Integer,
        nullable=True,
    )

    production_station_id = Column(
        Integer,
        nullable=True,
    )

    product_name_snapshot = Column(
        String,
        nullable=True,
    )

    screen_enabled_snapshot = Column(
        Boolean,
        nullable=True,
    )

    printer_enabled_snapshot = Column(
        Boolean,
        nullable=True,
    )

    cancelled_at = Column(
        DateTime(timezone=True),
        nullable=True
    )

    cancelled_by_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=True
    )

    cancellation_reason = Column(
        Text,
        nullable=True
    )

    __table_args__ = (

        # ---------------------------------------------------
        # Índice 
        # ---------------------------------------------------

        Index(
            "ix_order_items_order_status",
            "order_id",
            "status",
        ),

        # ---------------------------------------------------
        # El despacho debe corresponder al mismo restaurante
        # Y a la misma orden.
        # ---------------------------------------------------

        ForeignKeyConstraint(
            [
                "restaurant_id",
                "order_id",
                "dispatch_id",
            ],
            [
                "order_dispatches.restaurant_id",
                "order_dispatches.order_id",
                "order_dispatches.id",
            ],
            name="fk_order_item_dispatch_per_order",
        ),

        # ---------------------------------------------------
        # La estación histórica debe pertenecer
        # al mismo restaurante.
        # ---------------------------------------------------

        ForeignKeyConstraint(
            [
                "restaurant_id",
                "production_station_id",
            ],
            [
                "production_stations.restaurant_id",
                "production_stations.id",
            ],
            name="fk_order_item_station_per_restaurant",
        ),

        # ---------------------------------------------------
        # La instantánea debe estar completamente ausente
        # o completamente definida.
        # ---------------------------------------------------

        CheckConstraint(
            """
            (
                dispatch_id IS NULL
                AND production_station_id IS NULL
                AND product_name_snapshot IS NULL
                AND screen_enabled_snapshot IS NULL
                AND printer_enabled_snapshot IS NULL
            )
            OR
            (
                dispatch_id IS NOT NULL
                AND production_station_id IS NOT NULL
                AND product_name_snapshot IS NOT NULL
                AND screen_enabled_snapshot IS NOT NULL
                AND printer_enabled_snapshot IS NOT NULL
            )
            """,
            name="ck_order_item_dispatch_snapshot",
        ),

        # ---------------------------------------------------
        # Un item pendiente no puede pertenecer
        # a un despacho confirmado.
        # ---------------------------------------------------

        CheckConstraint(
            """
            dispatch_id IS NULL
            OR status <> 'PENDING'
            """,
            name="ck_order_item_dispatched_status",
        ),

        # ---------------------------------------------------
        # Un producto enviado debe tener al menos
        # un canal de producción habilitado.
        # ---------------------------------------------------

        CheckConstraint(
            """
            dispatch_id IS NULL
            OR screen_enabled_snapshot IS TRUE
            OR printer_enabled_snapshot IS TRUE
            """,
            name="ck_order_item_dispatch_channel",
        ),

        # ---------------------------------------------------
        # El nombre histórico no puede estar vacío.
        # ---------------------------------------------------

        CheckConstraint(
            """
            product_name_snapshot IS NULL
            OR btrim(product_name_snapshot) <> ''
            """,
            name="ck_order_item_snapshot_product_name",
        ),

        # ---------------------------------------------------
        # Recuperación eficiente de los items de un despacho.
        # ---------------------------------------------------

        Index(
            "ix_order_items_dispatch",
            "restaurant_id",
            "order_id",
            "dispatch_id",
        ),

        # ---------------------------------------------------
        # Consultas de producción por estación histórica.
        # ---------------------------------------------------

        Index(
            "ix_order_items_production_station",
            "restaurant_id",
            "production_station_id",
            "status",
        ),

        UniqueConstraint(
            "restaurant_id", "order_id", "id",
            name="uq_order_item_restaurant_order_id",
        ),

    )

    order = relationship(
        "Order",
        back_populates="items"
    )

    product = relationship("Product")

    restaurant = relationship(
        "Restaurant",
        back_populates="order_items"
    )