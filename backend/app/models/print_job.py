from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    Boolean,
    ForeignKey,
    ForeignKeyConstraint,
    UniqueConstraint,
    CheckConstraint,
    Identity,
    Index,
    Enum as SQLEnum,
    func,
    text,
)

from sqlalchemy.orm import (
    Mapped,
    mapped_column,
)

from sqlalchemy.dialects.postgresql import (
    JSONB,
    UUID,
)

from app.db.base_class import Base

from app.models.enums import (
    KitchenTicketType,
    PrintJobStatus,
)


class PrintJob(Base):

    __tablename__ = "print_jobs"

    # -----------------------------------------------------------------
    # Identificación
    # -----------------------------------------------------------------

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

    printer_id = Column(
        Integer,
        nullable=False,
    )

    station_id = Column(
        Integer,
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

    requested_by_id = Column(
        Integer,
        nullable=False,
    )

    # -----------------------------------------------------------------
    # Contenido del trabajo
    # -----------------------------------------------------------------

    ticket_type = Column(
        SQLEnum(
            KitchenTicketType,
            name="kitchen_ticket_type",
        ),
        nullable=False,
    )

    payload = Column(
        JSONB,
        nullable=False,
    )

    # -----------------------------------------------------------------
    # Estado y reintentos
    # -----------------------------------------------------------------

    status = Column(
        SQLEnum(
            PrintJobStatus,
            name="print_job_status",
        ),
        nullable=False,
        default=PrintJobStatus.PENDING,
        server_default=text("'PENDING'"),
    )

    attempts = Column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    max_attempts = Column(
        Integer,
        nullable=False,
        default=6,
        server_default=text("6"),
    )

    retry_cycle_start_attempt: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    authorized_resend: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    next_attempt_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )



    # -----------------------------------------------------------------
    # Fechas
    # -----------------------------------------------------------------

    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    started_at = Column(
        DateTime(timezone=True),
        nullable=True,
    )

    sent_at = Column(
        DateTime(timezone=True),
        nullable=True,
    )

    finished_at = Column(
        DateTime(timezone=True),
        nullable=True,
    )

    # -----------------------------------------------------------------
    # Control del trabajador
    # -----------------------------------------------------------------

    worker_id = Column(
        String(100),
        nullable=True,
    )

    claim_token = Column(
        UUID(as_uuid=True),
        nullable=True,
    )

    # -----------------------------------------------------------------
    # Información de errores
    # -----------------------------------------------------------------

    last_error_code = Column(
        String(100),
        nullable=True,
    )

    last_error = Column(
        Text,
        nullable=True,
    )

    # -----------------------------------------------------------------
    # Reimpresiones
    # -----------------------------------------------------------------

    reprint_of_id = Column(
        Integer,
        nullable=True,
    )

    # -----------------------------------------------------------------
    # Cancelaciones
    # -----------------------------------------------------------------

    cancellation_id = Column(Integer, nullable=True)
    cancellation_of_id = Column(Integer, nullable=True)

    # -----------------------------------------------------------------
    # Restricciones e índices
    # -----------------------------------------------------------------

    __table_args__ = (

        # Identificación compuesta por restaurante.

        UniqueConstraint(
            "restaurant_id",
            "id",
            name="uq_print_job_restaurant_id",
        ),

        # Una operación genera como máximo
        # un trabajo por estación.

        UniqueConstraint(
            "restaurant_id",
            "operation_id",
            "station_id",
            name="uq_print_job_operation_station",
        ),

        # Impresora perteneciente al restaurante.

        ForeignKeyConstraint(
            ["restaurant_id", "printer_id"],
            ["printers.restaurant_id", "printers.id"],
            name="fk_print_job_printer_per_restaurant",
        ),

        # Estación perteneciente al restaurante.

        ForeignKeyConstraint(
            ["restaurant_id", "station_id"],
            [
                "production_stations.restaurant_id",
                "production_stations.id",
            ],
            name="fk_print_job_station_per_restaurant",
        ),

        # Orden perteneciente al restaurante.

        ForeignKeyConstraint(
            ["restaurant_id", "order_id"],
            ["orders.restaurant_id", "orders.id"],
            name="fk_print_job_order_per_restaurant",
        ),

        # Usuario perteneciente al restaurante.

        ForeignKeyConstraint(
            ["restaurant_id", "requested_by_id"],
            ["users.restaurant_id", "users.id"],
            name="fk_print_job_user_per_restaurant",
        ),

        # La reimpresión debe pertenecer
        # al mismo restaurante.

        ForeignKeyConstraint(
            ["restaurant_id", "reprint_of_id"],
            ["print_jobs.restaurant_id", "print_jobs.id"],
            name="fk_print_job_reprint_per_restaurant",
        ),

        # Cantidad de intentos válida.

        CheckConstraint(
            "attempts >= 0",
            name="ck_print_job_attempts_non_negative",
        ),

        CheckConstraint(
            "max_attempts >= 1",
            name="ck_print_job_max_attempts_positive",
        ),

        CheckConstraint(
            "attempts <= max_attempts",
            name="ck_print_job_attempts_limit",
        ),

        # Un trabajo no puede ser copia de sí mismo.

        CheckConstraint(
            "reprint_of_id IS NULL OR reprint_of_id <> id",
            name="ck_print_job_not_self_reprint",
        ),

        # Un trabajo enviado debe tener fecha de envío.

        CheckConstraint(
            "status <> 'SENT' OR sent_at IS NOT NULL",
            name="ck_print_job_sent_at",
        ),

        # Un trabajo en procesamiento debe estar
        # reservado por un trabajador.

        CheckConstraint(
            """
            (
                status = 'PROCESSING'
                AND worker_id IS NOT NULL
                AND claim_token IS NOT NULL
                AND started_at IS NOT NULL
            )
            OR
            (
                status <> 'PROCESSING'
                AND worker_id IS NULL
                AND claim_token IS NULL
            )
            """,
            name="ck_print_job_worker_claim",
        ),

        # El payload debe ser un objeto JSON.

        CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name="ck_print_job_payload_object",
        ),

        # El punto de inicio del ciclo nunca pueda ser negativo
        #  ni superior a los intentos históricos.

        CheckConstraint(
            "retry_cycle_start_attempt >= 0 "
            "AND retry_cycle_start_attempt <= attempts",
            name="ck_print_job_retry_cycle_start",
        ),

        # Un trabajo confirmado debe tener fecha de finalización.

        CheckConstraint(
            "status <> 'CONFIRMED' "
            "OR finished_at IS NOT NULL",
            name="ck_print_job_confirmed_finished_at",
        ),

        # Selección eficiente de trabajos pendientes.

        Index(
            "ix_print_job_polling",
            "next_attempt_at",
            "id",
            postgresql_where=text(
                "status IN ('PENDING', 'RETRY_WAIT')"
            ),
        ),

        # Trabajos asociados a una impresora.

        Index(
            "ix_print_job_printer_queue",
            "restaurant_id",
            "printer_id",
            "id",
        ),

        # Consultar historial de un pedido.

        Index(
            "ix_print_job_order",
            "restaurant_id",
            "order_id",
        ),

        # Consultar historial por estación.

        Index(
            "ix_print_job_station",
            "restaurant_id",
            "station_id",
            "id",
        ),

        # Consultas administrativas.

        Index(
            "ix_print_job_restaurant_status",
            "restaurant_id",
            "status",
        ),

        # Recuperación de trabajos interrumpidos.

        Index(
            "ix_print_job_processing",
            "started_at",
            postgresql_where=text(
                "status = 'PROCESSING'"
            ),
        ),

        # Una impresora no puede tener dos trabajos
        # en procesamiento simultáneamente.

        Index(
            "uq_print_job_processing_per_printer",
            "printer_id",
            unique=True,
            postgresql_where=text(
                "status = 'PROCESSING'"
            ),
        ),

        UniqueConstraint(
            "restaurant_id", "order_id", "station_id", "printer_id", "id",
            name="uq_print_job_cancellation_route",
        ),
        UniqueConstraint(
            "restaurant_id", "cancellation_id", "cancellation_of_id",
            name="uq_print_job_cancellation_source",
        ),
        ForeignKeyConstraint(
            ["restaurant_id", "order_id", "cancellation_id"],
            ["order_cancellations.restaurant_id", "order_cancellations.order_id", "order_cancellations.id"],
            name="fk_print_job_cancellation_operation",
        ),
        ForeignKeyConstraint(
            ["restaurant_id", "order_id", "station_id", "printer_id", "cancellation_of_id"],
            ["print_jobs.restaurant_id", "print_jobs.order_id", "print_jobs.station_id", "print_jobs.printer_id", "print_jobs.id"],
            name="fk_print_job_cancellation_source",
        ),
        CheckConstraint(
            "(cancellation_id IS NULL AND cancellation_of_id IS NULL) OR "
            "(cancellation_id IS NOT NULL AND cancellation_of_id IS NOT NULL "
            "AND ticket_type = 'CANCELLATION' AND reprint_of_id IS NULL "
            "AND cancellation_of_id < id)",
            name="ck_print_job_cancellation_link",
        ),

    )