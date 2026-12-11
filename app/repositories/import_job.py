from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.import_job import ImportJob


MAX_IMPORT_ATTEMPTS = 5
IMPORT_LOCK_TIMEOUT_SECONDS = 300


async def create_import_job(
    db: AsyncSession,
    *,
    user_id: UUID,
    original_filename: str,
    storage_key: str,
    file_sha256: str | None = None,
    job_id: UUID | None = None,
) -> ImportJob:
    job = ImportJob(
        id=job_id or uuid4(),
        user_id=user_id,
        original_filename=original_filename,
        storage_key=storage_key,
        file_sha256=file_sha256,
        status="queued",
    )

    db.add(job)
    await db.flush()
    return job


async def get_user_import_job_by_hash(
    db: AsyncSession,
    *,
    user_id: UUID,
    file_sha256: str,
) -> ImportJob | None:
    result = await db.execute(
        select(ImportJob)
        .where(
            ImportJob.user_id == user_id,
            ImportJob.file_sha256 == file_sha256,
        )
        .order_by(ImportJob.created_at.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_user_import_job(
    db: AsyncSession,
    *,
    user_id: UUID,
    job_id: UUID,
) -> ImportJob | None:
    result = await db.execute(
        select(ImportJob).where(
            ImportJob.id == job_id,
            ImportJob.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def claim_next_import_job(
    db: AsyncSession,
    *,
    lock_timeout_seconds: int = IMPORT_LOCK_TIMEOUT_SECONDS,
    max_attempts: int = MAX_IMPORT_ATTEMPTS,
) -> ImportJob | None:
    """
    Claim the oldest available import job.

    A job is available when:
    - It is queued; or
    - It is processing but its worker lease has expired.

    Jobs that have exhausted their attempts are marked failed
    instead of being claimed again.

    The caller owns the transaction and must commit the claim.
    """
    if lock_timeout_seconds < 1:
        raise ValueError("lock_timeout_seconds must be positive.")

    if max_attempts < 1:
        raise ValueError("max_attempts must be positive.")

    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(
        seconds=lock_timeout_seconds,
    )

    # Fail queued or stale processing jobs that exhausted retries.
    exhausted_jobs = update(ImportJob).where(
        or_(
            and_(
                ImportJob.status == "queued",
                ImportJob.attempts >= max_attempts,
            ),
            and_(
                ImportJob.status == "processing",
                ImportJob.locked_at.is_not(None),
                ImportJob.locked_at < stale_before,
                ImportJob.attempts >= max_attempts,
            ),
        )
    ).values(
        status="failed",
        locked_at=None,
        completed_at=now,
        last_error="Import job exceeded maximum retry attempts.",
    )

    await db.execute(exhausted_jobs)

    # Select one queued or stale job, without blocking other workers.
    statement = (
        select(ImportJob)
        .where(
            ImportJob.attempts < max_attempts,
            or_(
                ImportJob.status == "queued",
                and_(
                    ImportJob.status == "processing",
                    ImportJob.locked_at.is_not(None),
                    ImportJob.locked_at < stale_before,
                ),
            ),
        )
        .order_by(
            ImportJob.created_at.asc(),
            ImportJob.id.asc(),
        )
        .limit(1)
        .with_for_update(skip_locked=True)
    )

    result = await db.execute(statement)
    job = result.scalar_one_or_none()

    if job is None:
        return None

    job.status = "processing"
    job.attempts += 1
    job.locked_at = now

    # Preserve the timestamp of the first processing attempt.
    if job.started_at is None:
        job.started_at = now

    job.completed_at = None
    job.last_error = None

    await db.flush()
    return job