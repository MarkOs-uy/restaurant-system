"""add persistent print jobs

Revision ID: dcda26dab946
Revises: 7e7adf0a7bd7
Create Date: 2026-12-08 20:42:05.085602

"""

from typing import Sequence, Union

from alembic import op

import sqlalchemy as sa

from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.

revision: str = "dcda26dab946"

down_revision: Union[str, Sequence[str], None] = (
    "7e7adf0a7bd7"
)

branch_labels: Union[str, Sequence[str], None] = None

depends_on: Union[str, Sequence[str], None] = None


# =====================================================================
# UPGRADE
# =====================================================================

def upgrade() -> None:

    """Upgrade schema."""

    # -----------------------------------------------------------------
    # 1. Crear restricciones únicas en tablas referenciadas.
    #
    # Deben existir antes de crear las claves foráneas
    # compuestas de print_jobs.
    # -----------------------------------------------------------------

    op.create_unique_constraint(
        "uq_order_restaurant_id",
        "orders",
        ["restaurant_id", "id"],
    )

    op.create_unique_constraint(
        "uq_station_restaurant_id",
        "production_stations",
        ["restaurant_id", "id"],
    )

    op.create_unique_constraint(
        "uq_user_restaurant_id",
        "users",
        ["restaurant_id", "id"],
    )

    # -----------------------------------------------------------------
    # 2. Crear tabla print_jobs
    # -----------------------------------------------------------------

    op.create_table(

        "print_jobs",

        # -------------------------------------------------------------
        # Identificación
        # -------------------------------------------------------------

        sa.Column(
            "id",
            sa.Integer(),
            sa.Identity(always=False),
            nullable=False,
        ),

        sa.Column(
            "restaurant_id",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "printer_id",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "station_id",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "order_id",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "operation_id",
            sa.UUID(),
            nullable=False,
        ),

        sa.Column(
            "requested_by_id",
            sa.Integer(),
            nullable=False,
        ),

        # -------------------------------------------------------------
        # Contenido del trabajo
        # -------------------------------------------------------------

        sa.Column(
            "ticket_type",
            sa.Enum(
                "NEW_ORDER",
                "ADDITION",
                "CANCELLATION",
                name="kitchen_ticket_type",
            ),
            nullable=False,
        ),

        sa.Column(
            "payload",
            postgresql.JSONB(
                astext_type=sa.Text(),
            ),
            nullable=False,
        ),

        # -------------------------------------------------------------
        # Estado y reintentos
        # -------------------------------------------------------------

        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "PROCESSING",
                "RETRY_WAIT",
                "SENT",
                "FAILED",
                "UNCERTAIN",
                "BLOCKED",
                "DISCARDED",
                name="print_job_status",
            ),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),

        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),

        sa.Column(
            "max_attempts",
            sa.Integer(),
            server_default=sa.text("6"),
            nullable=False,
        ),

        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        # -------------------------------------------------------------
        # Fechas
        # -------------------------------------------------------------

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "sent_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "finished_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        # -------------------------------------------------------------
        # Control del trabajador
        # -------------------------------------------------------------

        sa.Column(
            "worker_id",
            sa.String(length=100),
            nullable=True,
        ),

        sa.Column(
            "claim_token",
            sa.UUID(),
            nullable=True,
        ),

        # -------------------------------------------------------------
        # Información de errores
        # -------------------------------------------------------------

        sa.Column(
            "last_error_code",
            sa.String(length=100),
            nullable=True,
        ),

        sa.Column(
            "last_error",
            sa.Text(),
            nullable=True,
        ),

        # -------------------------------------------------------------
        # Reimpresiones
        # -------------------------------------------------------------

        sa.Column(
            "reprint_of_id",
            sa.Integer(),
            nullable=True,
        ),

        # -------------------------------------------------------------
        # Clave primaria
        # -------------------------------------------------------------

        sa.PrimaryKeyConstraint("id"),

        # -------------------------------------------------------------
        # Restricciones de unicidad
        # -------------------------------------------------------------

        sa.UniqueConstraint(
            "restaurant_id",
            "id",
            name="uq_print_job_restaurant_id",
        ),

        sa.UniqueConstraint(
            "restaurant_id",
            "operation_id",
            "station_id",
            name="uq_print_job_operation_station",
        ),

        # -------------------------------------------------------------
        # Claves foráneas
        # -------------------------------------------------------------

        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
        ),

        sa.ForeignKeyConstraint(
            ["restaurant_id", "order_id"],
            ["orders.restaurant_id", "orders.id"],
            name="fk_print_job_order_per_restaurant",
        ),

        sa.ForeignKeyConstraint(
            ["restaurant_id", "printer_id"],
            ["printers.restaurant_id", "printers.id"],
            name="fk_print_job_printer_per_restaurant",
        ),

        sa.ForeignKeyConstraint(
            ["restaurant_id", "station_id"],
            [
                "production_stations.restaurant_id",
                "production_stations.id",
            ],
            name="fk_print_job_station_per_restaurant",
        ),

        sa.ForeignKeyConstraint(
            ["restaurant_id", "requested_by_id"],
            ["users.restaurant_id", "users.id"],
            name="fk_print_job_user_per_restaurant",
        ),

        sa.ForeignKeyConstraint(
            ["restaurant_id", "reprint_of_id"],
            [
                "print_jobs.restaurant_id",
                "print_jobs.id",
            ],
            name="fk_print_job_reprint_per_restaurant",
        ),

        # -------------------------------------------------------------
        # Restricciones de cantidad de intentos
        # -------------------------------------------------------------

        sa.CheckConstraint(
            "attempts >= 0",
            name="ck_print_job_attempts_non_negative",
        ),

        sa.CheckConstraint(
            "max_attempts >= 1",
            name="ck_print_job_max_attempts_positive",
        ),

        sa.CheckConstraint(
            "attempts <= max_attempts",
            name="ck_print_job_attempts_limit",
        ),

        # -------------------------------------------------------------
        # Restricciones de reimpresión
        # -------------------------------------------------------------

        sa.CheckConstraint(
            "reprint_of_id IS NULL OR reprint_of_id <> id",
            name="ck_print_job_not_self_reprint",
        ),

        # -------------------------------------------------------------
        # Restricciones de estado
        # -------------------------------------------------------------

        sa.CheckConstraint(
            "status <> 'SENT' OR sent_at IS NOT NULL",
            name="ck_print_job_sent_at",
        ),

        sa.CheckConstraint(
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

        # -------------------------------------------------------------
        # Validación del payload
        # -------------------------------------------------------------

        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name="ck_print_job_payload_object",
        ),

    )

    # -----------------------------------------------------------------
    # 3. Crear índices
    # -----------------------------------------------------------------

    op.create_index(
        "ix_print_job_order",
        "print_jobs",
        ["restaurant_id", "order_id"],
        unique=False,
    )

    op.create_index(
        "ix_print_job_polling",
        "print_jobs",
        ["next_attempt_at", "id"],
        unique=False,
        postgresql_where=sa.text(
            "status IN ('PENDING', 'RETRY_WAIT')"
        ),
    )

    op.create_index(
        "ix_print_job_printer_queue",
        "print_jobs",
        ["restaurant_id", "printer_id", "id"],
        unique=False,
    )

    op.create_index(
        "ix_print_job_processing",
        "print_jobs",
        ["started_at"],
        unique=False,
        postgresql_where=sa.text(
            "status = 'PROCESSING'"
        ),
    )

    op.create_index(
        "ix_print_job_restaurant_status",
        "print_jobs",
        ["restaurant_id", "status"],
        unique=False,
    )

    op.create_index(
        "ix_print_job_station",
        "print_jobs",
        ["restaurant_id", "station_id", "id"],
        unique=False,
    )

    # Solamente un trabajo PROCESSING por impresora.

    op.create_index(
        "uq_print_job_processing_per_printer",
        "print_jobs",
        ["printer_id"],
        unique=True,
        postgresql_where=sa.text(
            "status = 'PROCESSING'"
        ),
    )


# =====================================================================
# DOWNGRADE
# =====================================================================

def downgrade() -> None:

    """Downgrade schema."""

    # -----------------------------------------------------------------
    # 1. Eliminar índices
    # -----------------------------------------------------------------

    op.drop_index(
        "uq_print_job_processing_per_printer",
        table_name="print_jobs",
    )

    op.drop_index(
        "ix_print_job_station",
        table_name="print_jobs",
    )

    op.drop_index(
        "ix_print_job_restaurant_status",
        table_name="print_jobs",
    )

    op.drop_index(
        "ix_print_job_processing",
        table_name="print_jobs",
    )

    op.drop_index(
        "ix_print_job_printer_queue",
        table_name="print_jobs",
    )

    op.drop_index(
        "ix_print_job_polling",
        table_name="print_jobs",
    )

    op.drop_index(
        "ix_print_job_order",
        table_name="print_jobs",
    )

    # -----------------------------------------------------------------
    # 2. Eliminar tabla print_jobs.
    #
    # Esto elimina también sus claves foráneas y restricciones.
    # -----------------------------------------------------------------

    op.drop_table("print_jobs")

    # -----------------------------------------------------------------
    # 3. Eliminar restricciones de las tablas referenciadas.
    #
    # Ahora ya no existen claves foráneas que dependan de ellas.
    # -----------------------------------------------------------------

    op.drop_constraint(
        "uq_user_restaurant_id",
        "users",
        type_="unique",
    )

    op.drop_constraint(
        "uq_station_restaurant_id",
        "production_stations",
        type_="unique",
    )

    op.drop_constraint(
        "uq_order_restaurant_id",
        "orders",
        type_="unique",
    )

    # -----------------------------------------------------------------
    # 4. Eliminar tipos ENUM de PostgreSQL.
    # -----------------------------------------------------------------

    postgresql.ENUM(
        name="print_job_status",
    ).drop(
        op.get_bind(),
        checkfirst=True,
    )

    postgresql.ENUM(
        name="kitchen_ticket_type",
    ).drop(
        op.get_bind(),
        checkfirst=True,
    )