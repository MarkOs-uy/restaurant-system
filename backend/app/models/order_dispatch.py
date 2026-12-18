from sqlalchemy import (
    Column,
    Integer,
    DateTime,
    Identity,
    ForeignKey,
    ForeignKeyConstraint,
    UniqueConstraint,
    func,
)

from sqlalchemy.dialects.postgresql import UUID

from app.db.base_class import Base


class OrderDispatch(Base):

    """
    Registro histórico de una operación de envío a cocina.

    Cada despacho pertenece a una orden y representa
    un conjunto de items enviados en una misma operación.

    Su identificador de operación permite reconocer
    solicitudes repetidas sin duplicar los envíos.
    """

    __tablename__ = "order_dispatches"

    id = Column(
        Integer,
        Identity(),
        primary_key=True,
    )

    restaurant_id = Column(
        Integer,
        ForeignKey("restaurants.id"),
        nullable=False,
    )

    order_id = Column(
        Integer,
        nullable=False,
    )

    operation_id = Column(
        UUID(as_uuid=True),
        nullable=False,
    )

    sent_by_id = Column(
        Integer,
        nullable=False,
    )

    sent_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (

        # -------------------------------------------------
        # Una operación sólo puede ejecutarse una vez
        # dentro de un mismo restaurante.
        # -------------------------------------------------

        UniqueConstraint(
            "restaurant_id",
            "operation_id",
            name="uq_order_dispatch_operation",
        ),

        # -------------------------------------------------
        # Permite vincular items comprobando simultáneamente
        # restaurante, orden y despacho.
        # -------------------------------------------------

        UniqueConstraint(
            "restaurant_id",
            "order_id",
            "id",
            name="uq_order_dispatch_restaurant_order_id",
        ),

        # -------------------------------------------------
        # La orden debe pertenecer al restaurante.
        # -------------------------------------------------

        ForeignKeyConstraint(
            ["restaurant_id", "order_id"],
            ["orders.restaurant_id", "orders.id"],
            name="fk_order_dispatch_order_per_restaurant",
        ),

        # -------------------------------------------------
        # El usuario debe pertenecer al restaurante.
        # -------------------------------------------------

        ForeignKeyConstraint(
            ["restaurant_id", "sent_by_id"],
            ["users.restaurant_id", "users.id"],
            name="fk_order_dispatch_user_per_restaurant",
        ),

    )