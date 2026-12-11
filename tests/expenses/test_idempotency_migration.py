import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PRE_EXPIRY_REVISION = "550240f2a880"
HEAD_REVISION = "e042009b6045"


def _run_alembic(database_url: str, *args: str) -> None:
    """Run Alembic against the already validated test database URL."""
    db_name = make_url(database_url).database or ""
    if db_name != "expense_tracker_test":
        raise RuntimeError(
            f"Refusing Alembic command {args!r} against database {db_name!r}."
        )

    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    alembic_bin = Path(sys.executable).with_name("alembic")
    alembic_cmd = str(alembic_bin) if alembic_bin.exists() else shutil.which("alembic")
    if not alembic_cmd:
        raise RuntimeError("Could not locate 'alembic' executable.")

    result = subprocess.run(
        [alembic_cmd, *args],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Alembic {' '.join(args)} failed.\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )


async def test_existing_idempotency_records_are_backfilled_by_migration(
    test_database_url: str,
    test_engine: AsyncEngine,
) -> None:
    """Downgrade, insert a legacy row, and confirm upgrade backfills expires_at."""
    db_name = make_url(test_database_url).database
    assert db_name == "expense_tracker_test"

    async with test_engine.connect() as conn:
        current_db = (await conn.execute(text("SELECT current_database()"))).scalar_one()
        assert current_db == "expense_tracker_test"

    user_id = uuid.uuid4()
    record_id = uuid.uuid4()
    created_at = datetime(2026, 6, 1, 8, 30, tzinfo=timezone.utc)
    response_body = {"id": str(uuid.uuid4()), "version": 1}

    try:
        _run_alembic(test_database_url, "downgrade", PRE_EXPIRY_REVISION)

        async with test_engine.begin() as conn:
            current_db = (await conn.execute(text("SELECT current_database()"))).scalar_one()
            assert current_db == "expense_tracker_test"
            revision = (
                await conn.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert revision == PRE_EXPIRY_REVISION

            await conn.execute(
                text(
                    """
                    INSERT INTO users (
                        id, email, password_hash, full_name,
                        base_currency, is_active
                    ) VALUES (
                        :id, :email, :password_hash, :full_name,
                        'USD', true
                    )
                    """
                ),
                {
                    "id": user_id,
                    "email": f"backfill-{user_id.hex[:8]}@example.com",
                    "password_hash": "not-a-real-hash",
                    "full_name": "Backfill User",
                },
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO idempotency_records (
                        id, user_id, idempotency_key, request_hash,
                        response_status, response_body, created_at
                    ) VALUES (
                        :id, :user_id, :idempotency_key, :request_hash,
                        :response_status, CAST(:response_body AS json), :created_at
                    )
                    """
                ),
                {
                    "id": record_id,
                    "user_id": user_id,
                    "idempotency_key": "legacy-key",
                    "request_hash": "a" * 64,
                    "response_status": 201,
                    "response_body": json.dumps(response_body),
                    "created_at": created_at,
                },
            )

        _run_alembic(test_database_url, "upgrade", "head")

        async with test_engine.connect() as conn:
            current_db = (await conn.execute(text("SELECT current_database()"))).scalar_one()
            assert current_db == "expense_tracker_test"
            revision = (
                await conn.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert revision == HEAD_REVISION

            row = (
                await conn.execute(
                    text(
                        """
                        SELECT created_at, expires_at, request_hash, idempotency_key
                        FROM idempotency_records
                        WHERE id = :id
                        """
                    ),
                    {"id": record_id},
                )
            ).one()
            assert row.idempotency_key == "legacy-key"
            assert row.request_hash == "a" * 64
            assert row.expires_at - row.created_at == timedelta(hours=24)
            assert row.created_at == created_at

            nullable = (
                await conn.execute(
                    text(
                        """
                        SELECT is_nullable
                        FROM information_schema.columns
                        WHERE table_name = 'idempotency_records'
                          AND column_name = 'expires_at'
                        """
                    )
                )
            ).scalar_one()
            assert nullable == "NO"

            constraints = set(
                (
                    await conn.execute(
                        text(
                            """
                            SELECT conname
                            FROM pg_constraint
                            WHERE conrelid = 'idempotency_records'::regclass
                            """
                        )
                    )
                ).scalars().all()
            )
            assert "uq_idempotency_user_key" in constraints

            indexes = set(
                (
                    await conn.execute(
                        text(
                            """
                            SELECT indexname
                            FROM pg_indexes
                            WHERE tablename = 'idempotency_records'
                            """
                        )
                    )
                ).scalars().all()
            )
            assert "ix_idempotency_records_expires_at" in indexes
    finally:
        _run_alembic(test_database_url, "upgrade", "head")
        async with test_engine.begin() as conn:
            current_db = (await conn.execute(text("SELECT current_database()"))).scalar_one()
            if current_db != "expense_tracker_test":
                raise RuntimeError(
                    f"Safety abort: refusing cleanup on database {current_db!r}."
                )
            await conn.execute(
                text("DELETE FROM users WHERE id = :id"),
                {"id": user_id},
            )
