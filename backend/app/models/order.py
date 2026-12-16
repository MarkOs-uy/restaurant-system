import enum
import uuid
from sqlalchemy import (
    Column, 
    Integer, 
    Numeric, 
    ForeignKey, 
    String, 
    DateTime, 
    Enum, 
    Index, 
    Identity,
    Text,
    text,
    UniqueConstraint
)
from sqlalchemy.sql import func
from app.db.base_class import Base
from sqlalchemy.orm import relationship

class OrderStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    OPEN = "OPEN"
    SENT = "SENT"
    IN_PROGRESS = "IN_PROGRESS"
    READY = "READY"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, Identity(), primary_key=True)
    restaurant_id = Column(
        Integer,
        ForeignKey("restaurants.id"),
        nullable=False,
        index=True
    )
    table_id = Column(Integer, ForeignKey("tables.id"), nullable=False)

    status = Column(
        Enum(OrderStatus),
        default=OrderStatus.OPEN,
        nullable=False
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    closed_at = Column(
        DateTime(timezone=True),
        nullable=True
    )
    discount = Column(Numeric(10, 2), nullable=False, default=0)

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
    
    external_id = Column(
        String,
        unique=True,
        index=True,
        default=lambda: str(uuid.uuid4())
    )    
    __table_args__ = (

        Index(
            "ix_orders_restaurant_status",
            "restaurant_id",
            "status",
        ),

        UniqueConstraint(
            "restaurant_id",
            "id",
            name="uq_order_restaurant_id",
        ),

        Index(
            "uq_active_order_per_table",
            "restaurant_id",
            "table_id",
            unique=True,
            postgresql_where=text(
                "status IN ("
                "'DRAFT', "
                "'OPEN', "
                "'SENT', "
                "'IN_PROGRESS', "
                "'READY'"
                ")"
            ),
        ),

    )
    table = relationship("Table", back_populates="orders")
    restaurant = relationship("Restaurant", back_populates="orders")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    payments = relationship("Payment", back_populates="order", cascade="all, delete-orphan")
