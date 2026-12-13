from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    Integer,
    String,
    Boolean,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    CheckConstraint,
    Identity,
    Enum as SQLEnum,
    false,
    true,
)

from sqlalchemy.orm import relationship

from app.db.base_class import Base

from app.models.enums import (
    PrinterDriverType,
    PrinterConnectionType,
)


class Printer(Base):
    __tablename__ = "printers"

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

    name = Column(
        String,
        nullable=False
    )

    # -------------------------------------------------------------------------
    # Driver y tipo de conexión
    # -------------------------------------------------------------------------

    driver_type = Column(
        SQLEnum(
            PrinterDriverType,
            name="printer_driver_type"
        ),
        nullable=False,
        default=PrinterDriverType.ESCPOS
    )

    connection_type = Column(
        SQLEnum(
            PrinterConnectionType,
            name="printer_connection_type"
        ),
        nullable=False,
        default=PrinterConnectionType.TCP
    )

    # -------------------------------------------------------------------------
    # Configuración de conexión
    # -------------------------------------------------------------------------

    host = Column(
        String,
        nullable=True
    )

    port = Column(
        Integer,
        nullable=True,
        default=9100
    )

    # -------------------------------------------------------------------------
    # Configuración del papel
    # -------------------------------------------------------------------------

    paper_width_mm = Column(
        Integer,
        nullable=False,
        default=80
    )

    chars_per_line = Column(
        Integer,
        nullable=False,
        default=42
    )

    # -------------------------------------------------------------------------
    # Configuración de caracteres
    # -------------------------------------------------------------------------

    encoding = Column(
        String,
        nullable=False,
        default="cp850"
    )

    escpos_code_page = Column(
        Integer,
        nullable=True
    )

    disable_multibyte_mode = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false()
    )

    # -------------------------------------------------------------------------
    # Capacidades de la impresora
    # -------------------------------------------------------------------------

    supports_cut = Column(
        Boolean,
        nullable=False,
        default=True
    )

    # -------------------------------------------------------------------------
    # Estado y auditoría
    # -------------------------------------------------------------------------

    active = Column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true()
    )

    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )

    # -------------------------------------------------------------------------
    # Restricciones
    # -------------------------------------------------------------------------

    __table_args__ = (
        UniqueConstraint(
            "restaurant_id",
            "name",
            name="uq_printer_name_per_restaurant"
        ),

        UniqueConstraint(
            "restaurant_id",
            "id",
            name="uq_printer_restaurant_id"
        ),

        CheckConstraint(
            "port IS NULL OR port BETWEEN 1 AND 65535",
            name="ck_printer_valid_port"
        ),

        CheckConstraint(
            "paper_width_mm > 0",
            name="ck_printer_valid_paper_width"
        ),

        CheckConstraint(
            "chars_per_line > 0",
            name="ck_printer_valid_chars_per_line"
        ),

        CheckConstraint(
            "escpos_code_page IS NULL OR "
            "escpos_code_page BETWEEN 0 AND 255",
            name="ck_printer_valid_code_page"
        ),

        CheckConstraint(
            "connection_type != 'TCP' OR "
            "(host IS NOT NULL AND port IS NOT NULL)",
            name="ck_printer_tcp_configuration"
        ),
    )

    # -------------------------------------------------------------------------
    # Relaciones
    # -------------------------------------------------------------------------

    restaurant = relationship(
        "Restaurant",
        back_populates="printers"
    )

    stations = relationship(
        "ProductionStation",
        back_populates="printer",
        primaryjoin=(
            "and_("
            "Printer.restaurant_id == ProductionStation.restaurant_id, "
            "Printer.id == foreign(ProductionStation.printer_id)"
            ")"
        )
    )