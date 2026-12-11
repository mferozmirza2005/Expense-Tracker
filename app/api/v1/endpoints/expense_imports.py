import csv
import hashlib
import io
from pathlib import PurePosixPath
from uuid import uuid4, UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models.user import User
from app.db.session import get_db
from app.dependencies import get_current_user
from app.repositories.import_job import (
    create_import_job,
    get_user_import_job,
    get_user_import_job_by_hash,
)
from app.schemas.import_job import ImportJobResponse
from app.services.object_storage import (
    delete_file,
    upload_file,
)
from app.utils.csv_parser import normalize_headers


upload_router = APIRouter(
    prefix="/expenses",
    tags=["Expense Imports"],
)

status_router = APIRouter(
    prefix="/imports",
    tags=["Expense Imports"],
)

settings = get_settings()

CHUNK_SIZE = 1024 * 1024


async def validate_csv_upload(file: UploadFile) -> str:
    """
    Check the upload size and CSV header without loading the
    complete file into application memory.

    Returns the SHA-256 digest of the uploaded bytes.
    """
    total_size = 0
    header_sample = bytearray()
    digest = hashlib.sha256()

    while chunk := await file.read(CHUNK_SIZE):
        total_size += len(chunk)
        digest.update(chunk)

        if total_size > settings.IMPORT_MAX_FILE_SIZE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="CSV file exceeds the maximum allowed size.",
            )

        if len(header_sample) < 64 * 1024:
            remaining = (64 * 1024) - len(header_sample)
            header_sample.extend(chunk[:remaining])

    if total_size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded CSV file is empty.",
        )

    try:
        text = header_sample.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text))
        headers = next(reader, None)
        normalize_headers(headers)
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The file must be a valid UTF-8 CSV.",
        ) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None

    await file.seek(0)
    return digest.hexdigest()


@upload_router.post(
    "/import",
    response_model=ImportJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_expense_import(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    filename = file.filename or ""

    safe_filename = PurePosixPath(
        filename.replace("\\", "/")
    ).name

    if not safe_filename or not safe_filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only CSV files are accepted.",
        )

    safe_filename = safe_filename[:255]

    try:
        file_sha256 = await validate_csv_upload(file)

        existing = await get_user_import_job_by_hash(
            db,
            user_id=current_user.id,
            file_sha256=file_sha256,
        )
        if existing is not None:
            return existing

        job_id = uuid4()
        storage_key = f"imports/{current_user.id}/{job_id}/source.csv"
        object_uploaded = False

        try:
            await upload_file(
                key=storage_key,
                file_obj=file.file,
                content_type="text/csv",
            )
            object_uploaded = True

            job = await create_import_job(
                db,
                user_id=current_user.id,
                original_filename=safe_filename,
                storage_key=storage_key,
                file_sha256=file_sha256,
                job_id=job_id,
            )

            await db.commit()
            await db.refresh(job)
            return job

        except IntegrityError:
            await db.rollback()

            if object_uploaded:
                try:
                    await delete_file(key=storage_key)
                except Exception:
                    pass

            existing = await get_user_import_job_by_hash(
                db,
                user_id=current_user.id,
                file_sha256=file_sha256,
            )
            if existing is not None:
                return existing

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Unable to process CSV import.",
            ) from None

        except Exception as exc:
            await db.rollback()

            if object_uploaded:
                try:
                    await delete_file(key=storage_key)
                except Exception:
                    pass

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Unable to process CSV import.",
            ) from exc
    finally:
        await file.close()


@status_router.get(
    "/{job_id}",
    response_model=ImportJobResponse,
    status_code=status.HTTP_200_OK,
)
async def get_expense_import_status(
    job_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    job = await get_user_import_job(
        db,
        user_id=current_user.id,
        job_id=job_id,
    )

    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Import job not found.",
        )

    return job
