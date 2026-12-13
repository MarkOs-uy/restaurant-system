"""add printer multibyte mode configuration

Revision ID: 7e7adf0a7bd7
Revises: c65966f10125
Create Date: 2026-12-05 22:29:56.042235

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7e7adf0a7bd7'
down_revision: Union[str, Sequence[str], None] = 'c65966f10125'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:

    op.add_column(
        'printers',
        sa.Column(
            'disable_multibyte_mode',
            sa.Boolean(),
            server_default=sa.text('false'),
            nullable=False
        )
    )


def downgrade() -> None:

    op.drop_column(
        'printers',
        'disable_multibyte_mode'
    )