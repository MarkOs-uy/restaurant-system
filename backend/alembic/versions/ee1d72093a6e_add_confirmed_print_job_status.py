"""add confirmed print job status

Revision ID: ee1d72093a6e
Revises: 8ec350a1f960
Create Date: 2026-12-12 15:28:29.163812

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ee1d72093a6e'
down_revision: Union[str, Sequence[str], None] = '8ec350a1f960'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:

    with op.get_context().autocommit_block():

        op.execute(
            "ALTER TYPE print_job_status "
            "ADD VALUE IF NOT EXISTS 'CONFIRMED'"
        )


def downgrade() -> None:

    raise NotImplementedError(
        "Removing CONFIRMED requires a dedicated "
        "PostgreSQL enum migration."
    )