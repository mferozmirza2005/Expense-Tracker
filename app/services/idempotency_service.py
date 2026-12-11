import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.idempotency import IdempotencyRecord


IDEMPOTENCY_TTL = timedelta(hours=24)


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def generate_request_hash(payload: dict[str, Any]) -> str:
    """
    Generate a deterministic SHA-256 hash for a request payload.
    Dictionary key ordering does not affect the resulting hash.
    """
    serialized_payload = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )

    return hashlib.sha256(
        serialized_payload.encode("utf-8")
    ).hexdigest()


def compute_idempotency_lock_key(
    user_id: UUID,
    idempotency_key: str,
) -> int:
    """Derive a signed 64-bit PostgreSQL advisory lock key for (user_id, key)."""
    digest = hashlib.sha256(
        f"{user_id}:{idempotency_key}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def acquire_idempotency_lock(
    db: AsyncSession,
    *,
    user_id: UUID,
    idempotency_key: str,
) -> None:
    """Acquire a transaction-scoped PostgreSQL advisory lock for (user_id, key)."""
    lock_key = compute_idempotency_lock_key(user_id, idempotency_key)
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": lock_key},
    )


def is_idempotency_record_active(
    record: IdempotencyRecord,
    now: datetime,
) -> bool:
    """Return True when the record has not reached its expiration boundary."""
    return record.expires_at > now


async def get_idempotency_record(
    db: AsyncSession,
    *,
    user_id: UUID,
    idempotency_key: str,
) -> IdempotencyRecord | None:
    statement = select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user_id,
        IdempotencyRecord.idempotency_key == idempotency_key,
    )

    result = await db.execute(statement)

    return result.scalar_one_or_none()


async def delete_expired_idempotency_record(
    db: AsyncSession,
    *,
    user_id: UUID,
    idempotency_key: str,
    now: datetime,
) -> None:
    await db.execute(
        delete(IdempotencyRecord).where(
            IdempotencyRecord.user_id == user_id,
            IdempotencyRecord.idempotency_key == idempotency_key,
            IdempotencyRecord.expires_at <= now,
        )
    )


async def save_idempotency_record(
    db: AsyncSession,
    *,
    user_id: UUID,
    idempotency_key: str,
    request_hash: str,
    response_status: int,
    response_body: dict[str, Any],
    created_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> IdempotencyRecord:
    effective_created_at = created_at or utc_now()
    effective_expires_at = expires_at or (effective_created_at + IDEMPOTENCY_TTL)

    record = IdempotencyRecord(
        user_id=user_id,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        response_status=response_status,
        response_body=response_body,
        created_at=effective_created_at,
        expires_at=effective_expires_at,
    )

    db.add(record)

    await db.flush()

    return record
