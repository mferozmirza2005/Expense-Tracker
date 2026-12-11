import csv
import io
import logging
import tempfile

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import AppException
from app.db.models.category import Category
from app.db.models.import_job import ImportJob
from app.db.session import SessionFactory
from app.repositories.budget import lock_user_category
from app.repositories.import_job import (
    claim_next_import_job,
    MAX_IMPORT_ATTEMPTS,
)
from app.schemas.expense import ExpenseCreateRequest
from app.services.expense_service import create_expense_with_budget
from app.services.object_storage import (
    download_file_to,
    upload_file,
)
from app.utils.csv_parser import (
    is_blank_row,
    normalize_headers,
    parse_data_row,
)


logger = logging.getLogger(__name__)

ERROR_REPORT_COLUMNS = ("row_number", "error")

IMPORT_BATCH_SIZE = 100
ERROR_REPORT_MEMORY_LIMIT = 1024 * 1024
IMPORT_LOCK_TIMEOUT_SECONDS = 300


def _error_message(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        messages = []

        for error in exc.errors():
            field = ".".join(str(part) for part in error["loc"])
            messages.append(f"{field}: {error['msg']}")

        return "; ".join(messages)

    if isinstance(exc, AppException):
        return exc.message

    return str(exc)


def _expense_from_values(
    values: dict[str, str],
    category_id: UUID,
) -> ExpenseCreateRequest:
    payload: dict[str, object] = {
        "category_id": category_id,
        "amount": values["amount"],
        "currency": values["currency"],
        "spent_on": values["spent_on"],
    }
    description = values.get("description") or ""
    if description:
        payload["description"] = description
    return ExpenseCreateRequest.model_validate(payload)


async def _resolve_category_id(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: UUID,
    values: dict[str, str],
    id_cache: dict[UUID, bool],
    name_cache: dict[str, UUID | None],
) -> UUID:
    raw_id = values.get("category_id") or ""
    if raw_id:
        try:
            category_id = UUID(raw_id)
        except ValueError as exc:
            raise ValueError("category_id must be a UUID.") from exc

        if category_id not in id_cache:
            async with session_factory() as db:
                id_cache[category_id] = (
                    await db.scalar(
                        select(Category.id).where(
                            Category.id == category_id,
                            Category.user_id == user_id,
                        )
                    )
                ) is not None

        if not id_cache[category_id]:
            raise ValueError(
                "Category does not exist or does not belong to this user."
            )
        return category_id

    name = (values.get("category_name") or "").strip()
    cache_key = name.casefold()
    if cache_key not in name_cache:
        async with session_factory() as db:
            name_cache[cache_key] = await db.scalar(
                select(Category.id).where(
                    Category.user_id == user_id,
                    func.lower(Category.name) == name.lower(),
                )
            )

    resolved = name_cache[cache_key]
    if resolved is None:
        raise ValueError(
            "Category does not exist or does not belong to this user."
        )
    return resolved


async def _claim_job(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[UUID, int] | None:
    """Claim a job and commit the lease before doing external I/O."""
    async with session_factory() as db:
        async with db.begin():
            job = await claim_next_import_job(db)

            if job is None:
                return None

            claimed = (job.id, job.attempts)

    return claimed


async def _fail_job(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    attempt: int,
    error: str,
    terminal: bool = False,
) -> None:
    async with session_factory() as db:
        async with db.begin():
            job = await db.scalar(
                select(ImportJob)
                .where(ImportJob.id == job_id)
                .with_for_update()
            )

            if (
                job is None
                or job.status != "processing"
                or job.attempts != attempt
            ):
                return

            now = datetime.now(timezone.utc)
            job.locked_at = None
            job.last_error = error[:2000]

            if terminal or job.attempts >= MAX_IMPORT_ATTEMPTS:
                job.status = "failed"
                job.completed_at = now
            else:
                job.status = "queued"
                job.completed_at = None


async def _process_batch(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    attempt: int,
    batch: list[tuple[int, ExpenseCreateRequest | None, str | None]],
) -> None:
    """
    Commit expenses, budget events, counters and checkpoint atomically.

    The batch entries contain:
      (physical_csv_row_number, validated_payload, validation_error)
    """
    if not batch:
        return

    async with session_factory() as db:
        async with db.begin():
            job = await db.scalar(
                select(ImportJob)
                .where(ImportJob.id == job_id)
                .with_for_update()
            )

            if (
                job is None
                or job.status != "processing"
                or job.attempts != attempt
            ):
                raise RuntimeError("Import job lease was lost.")

            # A batch is only applied after the last committed physical row.
            pending = [
                entry
                for entry in batch
                if entry[0] > job.last_processed_row
            ]

            if not pending:
                return

            # Acquire all category locks in deterministic order before
            # creating any expenses. This reduces cross-worker deadlocks.
            category_ids = sorted(
                {
                    payload.category_id
                    for _, payload, error in pending
                    if payload is not None and error is None
                },
                key=str,
            )

            for category_id in category_ids:
                category = await lock_user_category(
                    db,
                    user_id=job.user_id,
                    category_id=category_id,
                )

                if category is None:
                    # The category may have been deleted after validation.
                    # Its individual row is rejected below.
                    continue

            imported = 0
            failed = 0

            for row_number, payload, validation_error in pending:
                if validation_error is not None or payload is None:
                    failed += 1
                    continue

                try:
                    await create_expense_with_budget(
                        db,
                        user_id=job.user_id,
                        data=payload,
                    )
                    imported += 1

                except AppException as exc:
                    if exc.status_code == 404:
                        failed += 1
                        continue
                    raise

            job.processed_rows += len(pending)
            job.imported_rows += imported
            job.failed_rows += failed
            job.last_processed_row = pending[-1][0]
            job.locked_at = datetime.now(timezone.utc)

            await db.flush()


async def _process_claimed_job(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    attempt: int,
) -> dict[str, Any]:
    source_key: str
    user_id: UUID

    async with session_factory() as db:
        job = await db.get(ImportJob, job_id)

        if job is None or job.status != "processing" or job.attempts != attempt:
            return {"job_id": str(job_id), "status": "lease_lost"}

        source_key = job.storage_key
        user_id = job.user_id

    report_key = f"imports/{user_id}/{job_id}/errors.csv"

    try:
        with tempfile.TemporaryFile(mode="w+b") as source_file:
            await download_file_to(
                key=source_key,
                destination=source_file,
            )

            source_file.seek(0)

            with tempfile.SpooledTemporaryFile(
                max_size=ERROR_REPORT_MEMORY_LIMIT,
                mode="w+b",
            ) as report_file:
                report_text = io.TextIOWrapper(
                    report_file,
                    encoding="utf-8",
                    newline="",
                )
                text_file = io.TextIOWrapper(
                    source_file,
                    encoding="utf-8-sig",
                    newline="",
                )

                try:
                    reader = csv.DictReader(text_file)

                    headers = normalize_headers(list(reader.fieldnames or []))
                    reader.fieldnames = headers

                    report_writer = csv.DictWriter(
                        report_text,
                        fieldnames=[
                            *ERROR_REPORT_COLUMNS,
                            *headers,
                        ],
                        extrasaction="ignore",
                    )
                    report_writer.writeheader()

                    category_id_cache: dict[UUID, bool] = {}
                    category_name_cache: dict[str, UUID | None] = {}
                    batch: list[
                        tuple[int, ExpenseCreateRequest | None, str | None]
                    ] = []

                    total_rows = 0
                    highest_row_number = 1

                    for row_number, row in enumerate(reader, start=2):
                        highest_row_number = row_number

                        if is_blank_row(row):
                            continue

                        total_rows += 1

                        try:
                            values = parse_data_row(row, headers)
                            category_id = await _resolve_category_id(
                                session_factory,
                                user_id=user_id,
                                values=values,
                                id_cache=category_id_cache,
                                name_cache=category_name_cache,
                            )
                            payload = _expense_from_values(values, category_id)
                            batch.append((row_number, payload, None))

                        except (ValidationError, ValueError) as exc:
                            message = _error_message(exc)

                            report_writer.writerow(
                                {
                                    "row_number": row_number,
                                    "error": message,
                                    **{
                                        header: row.get(header) or ""
                                        for header in headers
                                    },
                                }
                            )

                            batch.append((row_number, None, message))

                        if len(batch) >= IMPORT_BATCH_SIZE:
                            await _process_batch(
                                session_factory,
                                job_id=job_id,
                                attempt=attempt,
                                batch=batch,
                            )
                            batch.clear()

                    if batch:
                        await _process_batch(
                            session_factory,
                            job_id=job_id,
                            attempt=attempt,
                            batch=batch,
                        )

                    report_text.flush()
                    report_text.detach()
                    report_file.seek(0)

                    async with session_factory() as db:
                        async with db.begin():
                            job = await db.scalar(
                                select(ImportJob)
                                .where(ImportJob.id == job_id)
                                .with_for_update()
                            )

                            if (
                                job is None
                                or job.status != "processing"
                                or job.attempts != attempt
                            ):
                                raise RuntimeError("Import job lease was lost.")

                            # Skip the CSV header and check whether any error rows exist.
                            report_file.readline()
                            has_errors = bool(report_file.readline())

                            if has_errors:
                                report_file.seek(0)

                                try:
                                    await upload_file(
                                        key=report_key,
                                        file_obj=report_file,
                                        content_type="text/csv",
                                    )
                                    job.error_report_key = report_key

                                except Exception:
                                    logger.exception(
                                        "Could not upload error report for import job %s",
                                        job_id,
                                    )
                                    job.last_error = (
                                        "Import completed, but the error report "
                                        "could not be uploaded."
                                    )

                            job.total_rows = total_rows
                            job.status = "completed"
                            job.completed_at = datetime.now(timezone.utc)
                            job.locked_at = None

                            job.last_processed_row = max(
                                job.last_processed_row,
                                highest_row_number,
                            )

                finally:
                    # TextIOWrapper closes the underlying source file.
                    text_file.close()

        return {
            "job_id": str(job_id),
            "status": "completed",
        }

    except (UnicodeDecodeError, csv.Error, ValueError) as exc:
        await _fail_job(
            session_factory,
            job_id=job_id,
            attempt=attempt,
            error=str(exc),
            terminal=True,
        )

        return {
            "job_id": str(job_id),
            "status": "failed",
            "error": str(exc),
        }

    except Exception as exc:
        logger.exception("Import job %s failed", job_id)

        await _fail_job(
            session_factory,
            job_id=job_id,
            attempt=attempt,
            error=f"{type(exc).__name__}: {exc}",
        )

        return {
            "job_id": str(job_id),
            "status": "retrying",
            "error": str(exc),
        }


async def process_import_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession] = SessionFactory,
    batch_size: int = 1,
) -> dict[str, Any]:
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    results = []

    for _ in range(batch_size):
        claimed = await _claim_job(session_factory)

        if claimed is None:
            break

        job_id, attempt = claimed

        result = await _process_claimed_job(
            session_factory,
            job_id=job_id,
            attempt=attempt,
        )
        results.append(result)

    return {
        "claimed": len(results),
        "results": results,
    }