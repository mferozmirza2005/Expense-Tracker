"""add idempotency expires_at

Revision ID: a5937e526b1f
Revises: 550240f2a880
Create Date: 2026-12-10 21:55:13.363081

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a5937e526b1f'
down_revision: Union[str, Sequence[str], None] = '550240f2a880'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema with deterministic backfill from created_at."""
    op.add_column(
        "idempotency_records",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE idempotency_records "
            "SET expires_at = created_at + interval '24 hours' "
            "WHERE expires_at IS NULL"
        )
    )
    op.alter_column(
        "idempotency_records",
        "expires_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now() + interval '24 hours'"),
    )
    op.create_index(
        "ix_idempotency_records_expires_at",
        "idempotency_records",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_idempotency_records_expires_at", table_name="idempotency_records")
    op.drop_column("idempotency_records", "expires_at")
