from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.import_job import ImportJob
from app.repositories.import_job import get_user_import_job


async def get_import_job_status(
    db: AsyncSession,
    *,
    user_id: UUID,
    job_id: UUID,
) -> ImportJob | None:
    """Retrieve an import job while enforcing ownership."""
    return await get_user_import_job(
        db,
        user_id=user_id,
        job_id=job_id,
    )
