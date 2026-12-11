"""add import job row checkpoint

Revision ID: <GENERATED_REVISION>
Revises: b7c9d2e41f60
"""

from alembic import op
import sqlalchemy as sa


revision = "e042009b6045"
down_revision = "b7c9d2e41f60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "import_jobs",
        sa.Column(
            "last_processed_row",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
    )

    op.create_check_constraint(
        "ck_import_jobs_last_processed_row_nonnegative",
        "import_jobs",
        "last_processed_row >= 1",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_import_jobs_last_processed_row_nonnegative",
        "import_jobs",
        type_="check",
    )
    op.drop_column("import_jobs", "last_processed_row")