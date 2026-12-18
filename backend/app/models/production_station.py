from sqlalchemy.orm import relationship

from sqlalchemy import (
    Column,
    Integer,
    String,
    Boolean,
    ForeignKey,
    ForeignKeyConstraint,
    UniqueConstraint,
    CheckConstraint,
    Identity,
    false,
    true
)

from app.db.base_class import Base


class ProductionStation(Base):
    __tablename__ = "production_stations"

    id = Column(
        Integer,
        Identity(),
        primary_key=True
    )

    restaurant_id = Column(
        ForeignKey("restaurants.id"),
        nullable=False
    )

    name = Column(
        String,
        nullable=False
    )

    active = Column(
        Boolean,
        nullable=False,
        default=True
    )

    # -------------------------------------------------------------------------
    # Configuración de pantalla de producción
    # -------------------------------------------------------------------------

    screen_enabled = Column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
    )

    # -------------------------------------------------------------------------
    # Configuración de impresión
    # -------------------------------------------------------------------------

    printer_id = Column(
        Integer,
        nullable=True
    )

    printer_enabled = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false()
    )

    # -------------------------------------------------------------------------
    # Restricciones
    # -------------------------------------------------------------------------

    __table_args__ = (
        UniqueConstraint(
            "restaurant_id",
            "name",
            name="uq_station_name_per_restaurant"
        ),

        ForeignKeyConstraint(
            ["restaurant_id", "printer_id"],
            ["printers.restaurant_id", "printers.id"],
            name="fk_station_printer_per_restaurant"
        ),

        CheckConstraint(
            "NOT printer_enabled OR printer_id IS NOT NULL",
            name="ck_station_enabled_printer"
        ),

        CheckConstraint(
            "screen_enabled OR printer_enabled",
            name="ck_station_production_channel",
        ),

        UniqueConstraint(
            "restaurant_id",
            "id",
            name="uq_station_restaurant_id",
        ),

    )

    # -------------------------------------------------------------------------
    # Relaciones
    # -------------------------------------------------------------------------

    restaurant = relationship(
        "Restaurant",
        back_populates="stations"
    )

    products = relationship(
        "Product",
        back_populates="station"
    )

    printer = relationship(
        "Printer",
        back_populates="stations",
        primaryjoin=(
            "and_("
            "ProductionStation.restaurant_id == Printer.restaurant_id, "
            "foreign(ProductionStation.printer_id) == Printer.id"
            ")"
        )
    )
