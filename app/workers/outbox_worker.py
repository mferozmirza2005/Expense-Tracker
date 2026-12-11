import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.outbox import OutboxEvent
from app.db.session import SessionFactory
from app.repositories.outbox import (
    claim_pending_events,
    mark_event_failed,
    mark_event_processed,
)
from app.services.notification_service import create_budget_notification


logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5


async def _process_claimed_event(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    event_id: UUID,
    event_type: str,
    payload: dict[str, Any],
) -> bool:
    try:
        async with session_factory() as db:
            async with db.begin():
                event = await db.scalar(
                    select(OutboxEvent)
                    .where(OutboxEvent.id == event_id)
                    .with_for_update()
                )

                if event is None or event.status != "processing":
                    return False

                await create_budget_notification(
                    db,
                    event_type=event_type,
                    payload=payload,
                )

                await mark_event_processed(db, event=event)

        return True

    except Exception as exc:
        logger.exception(
            "Failed to process outbox event %s",
            event_id,
        )

        async with session_factory() as db:
            async with db.begin():
                event = await db.scalar(
                    select(OutboxEvent)
                    .where(OutboxEvent.id == event_id)
                    .with_for_update()
                )

                if event is not None and event.status == "processing":
                    await mark_event_failed(
                        db,
                        event=event,
                        error=f"{type(exc).__name__}: {exc}",
                        max_attempts=MAX_ATTEMPTS,
                    )

        return False


async def process_outbox_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession] = SessionFactory,
    batch_size: int = 50,
) -> dict[str, int]:
    if batch_size < 1:
        raise ValueError("batch_size must be greater than zero")

    # Claim in a short transaction. Committing releases SKIP LOCKED locks.
    async with session_factory() as db:
        events = await claim_pending_events(
            db,
            batch_size=batch_size,
        )

        claimed_events = [
            (
                event.id,
                event.event_type,
                dict(event.payload),
            )
            for event in events
        ]

        await db.commit()

    processed = 0
    failed = 0

    # Process each event in its own transaction.
    for event_id, event_type, payload in claimed_events:
        succeeded = await _process_claimed_event(
            session_factory,
            event_id=event_id,
            event_type=event_type,
            payload=payload,
        )

        if succeeded:
            processed += 1
        else:
            failed += 1

    return {
        "claimed": len(claimed_events),
        "processed": processed,
        "failed": failed,
    }
