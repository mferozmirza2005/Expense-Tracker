from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.receipt_cleanup import ReceiptCleanup


MAX_CLEANUP_ATTEMPTS = 5
CLEANUP_LOCK_TIMEOUT_SECONDS = 300


async def enqueue_receipt_cleanup(
    db: AsyncSession,
    *,
    user_id: UUID,
    object_key: str,
) -> None:
    statement = (
        insert(ReceiptCleanup)
        .values(
            user_id=user_id,
            object_key=object_key,
            status="pending",
        )
        .on_conflict_do_nothing(index_elements=["object_key"])
    )
    await db.execute(statement)


async def mark_cleanup_completed_by_key(
    db: AsyncSession,
    *,
    object_key: str,
) -> None:
    await db.execute(
        update(ReceiptCleanup)
        .where(ReceiptCleanup.object_key == object_key)
        .values(
            status="completed",
            locked_at=None,
            last_error=None,
        )
    )


async def claim_cleanup_tasks(
    db: AsyncSession,
    *,
    batch_size: int = 20,
    lock_timeout_seconds: int = CLEANUP_LOCK_TIMEOUT_SECONDS,
    max_attempts: int = MAX_CLEANUP_ATTEMPTS,
) -> list[ReceiptCleanup]:
    if batch_size < 1:
        raise ValueError("batch_size must be positive.")

    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=lock_timeout_seconds)

    exhausted = (
        update(ReceiptCleanup)
        .where(
            ReceiptCleanup.attempts >= max_attempts,
            or_(
                ReceiptCleanup.status == "pending",
                and_(
                    ReceiptCleanup.status == "processing",
                    ReceiptCleanup.locked_at.is_not(None),
                    ReceiptCleanup.locked_at < stale_before,
                ),
            ),
        )
        .values(
            status="failed",
            locked_at=None,
            last_error="Receipt cleanup exceeded maximum retry attempts.",
        )
    )
    await db.execute(exhausted)

    statement = (
        select(ReceiptCleanup)
        .where(
            ReceiptCleanup.attempts < max_attempts,
            (
                (ReceiptCleanup.status == "pending")
                | (
                    (ReceiptCleanup.status == "processing")
                    & (ReceiptCleanup.locked_at.is_not(None))
                    & (ReceiptCleanup.locked_at < stale_before)
                )
            ),
        )
        .order_by(ReceiptCleanup.created_at.asc(), ReceiptCleanup.id.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )

    result = await db.execute(statement)
    tasks = list(result.scalars().all())

    for task in tasks:
        task.status = "processing"
        task.attempts += 1
        task.locked_at = now

    await db.flush()
    return tasks


async def finish_cleanup_task(
    db: AsyncSession,
    *,
    task_id: UUID,
    attempt: int,
    status: str,
    error: str | None = None,
) -> bool:
    """Update a task only while this worker still owns the lease."""
    now = datetime.now(timezone.utc)
    values: dict[str, object] = {
        "status": status,
        "locked_at": None,
        "last_error": None if error is None else error[:2000],
    }
    if status == "pending":
        values["locked_at"] = None

    result = await db.execute(
        update(ReceiptCleanup)
        .where(
            ReceiptCleanup.id == task_id,
            ReceiptCleanup.attempts == attempt,
            ReceiptCleanup.status == "processing",
        )
        .values(**values, updated_at=now)
    )
    return result.rowcount == 1
