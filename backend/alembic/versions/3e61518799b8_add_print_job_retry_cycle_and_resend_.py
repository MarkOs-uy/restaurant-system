"""add print job retry cycle and resend metadata

Revision ID: 3e61518799b8
Revises: ee1d72093a6e
Create Date: 2026-12-12 15:33:21.560618

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3e61518799b8'
down_revision: Union[str, Sequence[str], None] = 'ee1d72093a6e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:

    op.add_column(
        "print_jobs",

        sa.Column(
            "retry_cycle_start_attempt",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )

    op.add_column(
        "print_jobs",

        sa.Column(
            "authorized_resend",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )

    op.create_check_constraint(
        "ck_print_job_retry_cycle_start",
        "print_jobs",
        "retry_cycle_start_attempt >= 0 "
        "AND retry_cycle_start_attempt <= attempts",
    )

    op.create_check_constraint(
        "ck_print_job_confirmed_finished_at",
        "print_jobs",
        "status <> 'CONFIRMED' "
        "OR finished_at IS NOT NULL",
    )


def downgrade() -> None:

    op.drop_constraint(
        "ck_print_job_confirmed_finished_at",
        "print_jobs",
        type_="check",
    )

    op.drop_constraint(
        "ck_print_job_retry_cycle_start",
        "print_jobs",
        type_="check",
    )

    op.drop_column(
        "print_jobs",
        "authorized_resend",
    )

    op.drop_column(
        "print_jobs",
        "retry_cycle_start_attempt",
    )