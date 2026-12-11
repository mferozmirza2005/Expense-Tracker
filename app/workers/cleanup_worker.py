import logging
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import SessionFactory
from app.repositories.receipt_cleanup import (
    MAX_CLEANUP_ATTEMPTS,
    claim_cleanup_tasks,
    finish_cleanup_task,
)
from app.services.object_storage import delete_file


logger = logging.getLogger(__name__)

CLEANUP_BATCH_SIZE = 20


def _owns_key(user_id: UUID, object_key: str) -> bool:
    prefix = f"receipts/{user_id}/"
    return object_key.startswith(prefix) and ".." not in object_key


async def process_cleanup_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession] = SessionFactory,
    batch_size: int = CLEANUP_BATCH_SIZE,
) -> dict[str, int]:
    """Delete receipt objects that were left behind after a failed S3 delete."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive.")

    async with session_factory() as db:
        async with db.begin():
            tasks = await claim_cleanup_tasks(db, batch_size=batch_size)
            claimed = [
                (task.id, task.user_id, task.object_key, task.attempts)
                for task in tasks
            ]

    deleted = 0
    failed = 0

    for task_id, user_id, object_key, attempt in claimed:
        if not _owns_key(user_id, object_key):
            async with session_factory() as db:
                async with db.begin():
                    await finish_cleanup_task(
                        db,
                        task_id=task_id,
                        attempt=attempt,
                        status="failed",
                        error="Refusing to delete an object outside the user prefix.",
                    )
            failed += 1
            continue

        try:
            await delete_file(key=object_key)
        except Exception as exc:
            logger.exception("Receipt cleanup failed for %s", object_key)
            terminal = attempt >= MAX_CLEANUP_ATTEMPTS
            async with session_factory() as db:
                async with db.begin():
                    await finish_cleanup_task(
                        db,
                        task_id=task_id,
                        attempt=attempt,
                        status="failed" if terminal else "pending",
                        error=f"{type(exc).__name__}: {exc}",
                    )
            failed += 1
            continue

        async with session_factory() as db:
            async with db.begin():
                owned = await finish_cleanup_task(
                    db,
                    task_id=task_id,
                    attempt=attempt,
                    status="completed",
                )

        if owned:
            deleted += 1
        else:
            failed += 1

    return {
        "claimed": len(claimed),
        "deleted": deleted,
        "failed": failed,
    }


async def run_cleanup_once() -> dict[str, Any]:
    return await process_cleanup_batch()
