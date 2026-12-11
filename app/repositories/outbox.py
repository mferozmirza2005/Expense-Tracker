from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.outbox import OutboxEvent


async def enqueue_event(
    db: AsyncSession,
    *,
    event_type: str,
    payload: dict[str, Any],
) -> OutboxEvent:
    event = OutboxEvent(
        event_type=event_type,
        payload=payload,
    )
    db.add(event)
    await db.flush()
    return event


async def claim_pending_events(
    db: AsyncSession,
    *,
    batch_size: int = 50,
    lock_timeout_seconds: int = 300,
) -> list[OutboxEvent]:
    now = datetime.now(timezone.utc)
    stale_lock_before = now - timedelta(seconds=lock_timeout_seconds)

    statement = (
        select(OutboxEvent)
        .where(
            OutboxEvent.available_at <= now,
            or_(
                OutboxEvent.status == "pending",
                (
                    (OutboxEvent.status == "processing")
                    & (OutboxEvent.locked_at < stale_lock_before)
                ),
            ),
        )
        .order_by(OutboxEvent.created_at.asc(), OutboxEvent.id.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )

    result = await db.execute(statement)
    events = list(result.scalars().all())

    for event in events:
        event.status = "processing"
        event.locked_at = now
        event.attempts += 1

    await db.flush()
    return events


async def mark_event_processed(
    db: AsyncSession,
    *,
    event: OutboxEvent,
) -> None:
    event.status = "processed"
    event.processed_at = datetime.now(timezone.utc)
    event.locked_at = None
    event.last_error = None
    await db.flush()


async def mark_event_failed(
    db: AsyncSession,
    *,
    event: OutboxEvent,
    error: str,
    max_attempts: int = 5,
) -> None:
    now = datetime.now(timezone.utc)

    event.locked_at = None
    event.last_error = error[:4000]

    if event.attempts >= max_attempts:
        event.status = "failed"
    else:
        event.status = "pending"
        delay_seconds = min(2 ** event.attempts, 300)
        from datetime import timedelta

        event.available_at = now + timedelta(seconds=delay_seconds)

    await db.flush()