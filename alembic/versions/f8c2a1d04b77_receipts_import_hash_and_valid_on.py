"""receipt cleanup, import file hash, and valid_on rename

Revision ID: f8c2a1d04b77
Revises: e042009b6045
"""

from alembic import op
import sqlalchemy as sa


revision = "f8c2a1d04b77"
down_revision = "e042009b6045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "exchange_rates",
        "effective_date",
        new_column_name="valid_on",
    )

    op.add_column(
        "import_jobs",
        sa.Column("file_sha256", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "uq_import_jobs_user_file_sha256",
        "import_jobs",
        ["user_id", "file_sha256"],
        unique=True,
        postgresql_where=sa.text("file_sha256 IS NOT NULL"),
    )

    op.create_table(
        "receipt_cleanups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_receipt_cleanups_attempts_nonnegative"),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')",
            name="ck_receipt_cleanups_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_receipt_cleanups_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_receipt_cleanups"),
        sa.UniqueConstraint("object_key", name="uq_receipt_cleanups_object_key"),
    )
    op.create_index(
        "ix_receipt_cleanups_status_locked_at",
        "receipt_cleanups",
        ["status", "locked_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_receipt_cleanups_status_locked_at",
        table_name="receipt_cleanups",
    )
    op.drop_table("receipt_cleanups")
    op.drop_index("uq_import_jobs_user_file_sha256", table_name="import_jobs")
    op.drop_column("import_jobs", "file_sha256")
    op.alter_column(
        "exchange_rates",
        "valid_on",
        new_column_name="effective_date",
    )
