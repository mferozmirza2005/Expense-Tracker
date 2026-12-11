"""add import job retry tracking

Revision ID: b7c9d2e41f60
Revises: 05e5857504b8
Create Date: 2026-12-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7c9d2e41f60"
down_revision: Union[str, Sequence[str], None] = "05e5857504b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "import_jobs",
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )

    op.add_column(
        "import_jobs",
        sa.Column(
            "locked_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.create_check_constraint(
        op.f("ck_import_jobs_attempts_nonnegative"),
        "import_jobs",
        "attempts >= 0",
    )

    op.create_index(
        "ix_import_jobs_status_locked_at",
        "import_jobs",
        ["status", "locked_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_import_jobs_status_locked_at",
        table_name="import_jobs",
    )

    op.drop_constraint(
        op.f("ck_import_jobs_attempts_nonnegative"),
        "import_jobs",
        type_="check",
    )

    op.drop_column("import_jobs", "locked_at")
    op.drop_column("import_jobs", "attempts")