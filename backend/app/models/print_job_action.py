from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Integer,
    Text,
    DateTime,
    Identity,
    ForeignKey,
    ForeignKeyConstraint,
    UniqueConstraint,
    CheckConstraint,
    Index,
    Enum as SQLEnum,
    func,
    text,
)

from sqlalchemy.dialects.postgresql import (
    UUID as PG_UUID,
    JSONB,
    ENUM as PG_ENUM,
)

from sqlalchemy.orm import (
    Mapped,
    mapped_column,
)

from app.db.base_class import Base

from app.models.enums import (
    PrintJobStatus,
    PrintJobActionType,
)


class PrintJobAction(Base):

    """
    Auditoría persistente de operaciones administrativas
    sobre trabajos de impresión.

    Cada registro representa una acción confirmada
    conjuntamente con la modificación del PrintJob.

    No representa los intentos automáticos del worker.
    """

    __tablename__ = "print_job_actions"

    # ---------------------------------------------------
    # Identificación
    # ---------------------------------------------------

    id: Mapped[int] = mapped_column(
        Integer,
        Identity(),
        primary_key=True,
    )

    restaurant_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("restaurants.id"),
        nullable=False,
    )

    print_job_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    actor_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    operation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
    )

    # ---------------------------------------------------
    # Acción administrativa
    # ---------------------------------------------------

    action_type: Mapped[PrintJobActionType] = mapped_column(
        SQLEnum(
            PrintJobActionType,
            name="print_job_action_type",
        ),
        nullable=False,
    )

    previous_status: Mapped[PrintJobStatus] = mapped_column(
        PG_ENUM(
            PrintJobStatus,
            name="print_job_status",
            create_type=False,
        ),
        nullable=False,
    )

    resulting_status: Mapped[PrintJobStatus] = mapped_column(
        PG_ENUM(
            PrintJobStatus,
            name="print_job_status",
            create_type=False,
        ),
        nullable=False,
    )

    reason: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # ---------------------------------------------------
    # Auditoría de intentos
    # ---------------------------------------------------

    previous_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    resulting_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    previous_max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    resulting_max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    # ---------------------------------------------------
    # Trabajo relacionado
    # ---------------------------------------------------

    related_job_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # ---------------------------------------------------
    # Información adicional
    # ---------------------------------------------------

    details: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # ---------------------------------------------------
    # Restricciones
    # ---------------------------------------------------

    __table_args__ = (

        # Aislamiento multi-tenant del trabajo.

        ForeignKeyConstraint(
            ["restaurant_id", "print_job_id"],
            ["print_jobs.restaurant_id", "print_jobs.id"],
            name="fk_pja_job_per_restaurant",
        ),

        # Aislamiento multi-tenant del actor.

        ForeignKeyConstraint(
            ["restaurant_id", "actor_id"],
            ["users.restaurant_id", "users.id"],
            name="fk_pja_actor_per_restaurant",
        ),

        # Aislamiento multi-tenant del trabajo relacionado.

        ForeignKeyConstraint(
            ["restaurant_id", "related_job_id"],
            ["print_jobs.restaurant_id", "print_jobs.id"],
            name="fk_pja_related_job_per_restaurant",
        ),

        # Idempotencia administrativa.

        UniqueConstraint(
            "restaurant_id",
            "operation_id",
            name="uq_print_job_action_operation",
        ),

        # Motivo obligatorio.

        CheckConstraint(
            "char_length(btrim(reason)) "
            "BETWEEN 1 AND 1000",
            name="ck_pja_reason_length",
        ),

        # Integridad de los contadores anteriores.

        CheckConstraint(
            "previous_attempts >= 0 "
            "AND previous_max_attempts >= 1 "
            "AND previous_attempts <= previous_max_attempts",
            name="ck_pja_previous_attempts",
        ),

        # Integridad de los contadores resultantes.

        CheckConstraint(
            "resulting_attempts >= 0 "
            "AND resulting_max_attempts >= 1 "
            "AND resulting_attempts <= resulting_max_attempts",
            name="ck_pja_resulting_attempts",
        ),

        # El trabajo original no puede relacionarse
        # consigo mismo.

        CheckConstraint(
            "related_job_id IS NULL "
            "OR related_job_id <> print_job_id",
            name="ck_pja_not_self_related",
        ),

        # Una reimpresión requiere un trabajo nuevo.
        # Las demás acciones operan sobre el original.

        CheckConstraint(
            "("
            "action_type = 'REPRINT' "
            "AND related_job_id IS NOT NULL"
            ") OR ("
            "action_type <> 'REPRINT' "
            "AND related_job_id IS NULL"
            ")",
            name="ck_pja_related_job_required",
        ),

        # Los detalles deben ser un objeto JSON.

        CheckConstraint(
            "jsonb_typeof(details) = 'object'",
            name="ck_pja_details_object",
        ),

        # Historial por trabajo.

        Index(
            "ix_pja_job_history",
            "restaurant_id",
            "print_job_id",
            "id",
        ),

        # Historial por usuario.

        Index(
            "ix_pja_actor_history",
            "restaurant_id",
            "actor_id",
            "id",
        ),

        # Historial cronológico del restaurante.

        Index(
            "ix_pja_restaurant_created",
            "restaurant_id",
            "created_at",
        ),

        # Búsqueda de acciones que originaron otro trabajo.

        Index(
            "ix_pja_related_job",
            "restaurant_id",
            "related_job_id",
        ),
    )