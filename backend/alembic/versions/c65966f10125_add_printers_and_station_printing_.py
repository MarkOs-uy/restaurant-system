"""add printers and station printing configuration

Revision ID: c65966f10125
Revises: f186e0156a8f
Create Date: 2026-11-28 17:42:59.817226

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c65966f10125'
down_revision: Union[str, Sequence[str], None] = 'f186e0156a8f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""

    # -------------------------------------------------------------------------
    # Crear tabla de impresoras
    # -------------------------------------------------------------------------

    op.create_table(
        'printers',

        sa.Column(
            'id',
            sa.Integer(),
            sa.Identity(always=False),
            nullable=False
        ),

        sa.Column(
            'restaurant_id',
            sa.Integer(),
            nullable=False
        ),

        sa.Column(
            'name',
            sa.String(),
            nullable=False
        ),

        sa.Column(
            'driver_type',
            sa.Enum(
                'ESCPOS',
                name='printer_driver_type'
            ),
            nullable=False
        ),

        sa.Column(
            'connection_type',
            sa.Enum(
                'TCP',
                name='printer_connection_type'
            ),
            nullable=False
        ),

        sa.Column(
            'host',
            sa.String(),
            nullable=True
        ),

        sa.Column(
            'port',
            sa.Integer(),
            nullable=True
        ),

        sa.Column(
            'paper_width_mm',
            sa.Integer(),
            nullable=False
        ),

        sa.Column(
            'chars_per_line',
            sa.Integer(),
            nullable=False
        ),

        sa.Column(
            'encoding',
            sa.String(),
            nullable=False
        ),

        sa.Column(
            'escpos_code_page',
            sa.Integer(),
            nullable=True
        ),

        sa.Column(
            'supports_cut',
            sa.Boolean(),
            nullable=False
        ),

        sa.Column(
            'active',
            sa.Boolean(),
            server_default=sa.text('true'),
            nullable=False
        ),

        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            nullable=False
        ),

        # ---------------------------------------------------------------------
        # Restricciones de integridad
        # ---------------------------------------------------------------------

        sa.CheckConstraint(
            "connection_type != 'TCP' OR "
            "(host IS NOT NULL AND port IS NOT NULL)",
            name='ck_printer_tcp_configuration'
        ),

        sa.CheckConstraint(
            'chars_per_line > 0',
            name='ck_printer_valid_chars_per_line'
        ),

        sa.CheckConstraint(
            'escpos_code_page IS NULL OR '
            'escpos_code_page BETWEEN 0 AND 255',
            name='ck_printer_valid_code_page'
        ),

        sa.CheckConstraint(
            'paper_width_mm > 0',
            name='ck_printer_valid_paper_width'
        ),

        sa.CheckConstraint(
            'port IS NULL OR port BETWEEN 1 AND 65535',
            name='ck_printer_valid_port'
        ),

        sa.ForeignKeyConstraint(
            ['restaurant_id'],
            ['restaurants.id']
        ),

        sa.PrimaryKeyConstraint('id'),

        sa.UniqueConstraint(
            'restaurant_id',
            'id',
            name='uq_printer_restaurant_id'
        ),

        sa.UniqueConstraint(
            'restaurant_id',
            'name',
            name='uq_printer_name_per_restaurant'
        )
    )

    # -------------------------------------------------------------------------
    # Índice por restaurante
    # -------------------------------------------------------------------------

    op.create_index(
        op.f('ix_printers_restaurant_id'),
        'printers',
        ['restaurant_id'],
        unique=False
    )

    # -------------------------------------------------------------------------
    # Configuración de impresión en estaciones existentes
    # -------------------------------------------------------------------------

    op.add_column(
        'production_stations',
        sa.Column(
            'printer_id',
            sa.Integer(),
            nullable=True
        )
    )

    op.add_column(
        'production_stations',
        sa.Column(
            'printer_enabled',
            sa.Boolean(),
            server_default=sa.text('false'),
            nullable=False
        )
    )

    # -------------------------------------------------------------------------
    # Garantizar aislamiento entre restaurantes
    # -------------------------------------------------------------------------

    op.create_foreign_key(
        'fk_station_printer_per_restaurant',
        'production_stations',
        'printers',
        ['restaurant_id', 'printer_id'],
        ['restaurant_id', 'id']
    )

    # -------------------------------------------------------------------------
    # No permitir impresión habilitada sin impresora asignada
    # -------------------------------------------------------------------------

    op.create_check_constraint(
        'ck_station_enabled_printer',
        'production_stations',
        'NOT printer_enabled OR printer_id IS NOT NULL'
    )


def downgrade() -> None:
    """Downgrade schema."""

    # -------------------------------------------------------------------------
    # Eliminar restricciones de las estaciones
    # -------------------------------------------------------------------------

    op.drop_constraint(
        'ck_station_enabled_printer',
        'production_stations',
        type_='check'
    )

    op.drop_constraint(
        'fk_station_printer_per_restaurant',
        'production_stations',
        type_='foreignkey'
    )

    # -------------------------------------------------------------------------
    # Eliminar configuración de impresión
    # -------------------------------------------------------------------------

    op.drop_column(
        'production_stations',
        'printer_enabled'
    )

    op.drop_column(
        'production_stations',
        'printer_id'
    )

    # -------------------------------------------------------------------------
    # Eliminar índice y tabla de impresoras
    # -------------------------------------------------------------------------

    op.drop_index(
        op.f('ix_printers_restaurant_id'),
        table_name='printers'
    )

    op.drop_table('printers')

    # -------------------------------------------------------------------------
    # Eliminar tipos ENUM nativos de PostgreSQL
    # -------------------------------------------------------------------------

    sa.Enum(
        'TCP',
        name='printer_connection_type'
    ).drop(
        op.get_bind(),
        checkfirst=True
    )

    sa.Enum(
        'ESCPOS',
        name='printer_driver_type'
    ).drop(
        op.get_bind(),
        checkfirst=True
    )