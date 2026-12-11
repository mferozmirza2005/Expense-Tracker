import csv
import io
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.models.expense import Expense
from app.db.models.import_job import ImportJob
from app.repositories.import_job import create_import_job
from app.workers import csv_worker


@pytest.mark.asyncio
async def test_import_worker_imports_valid_rows(
    test_session_factory,
    test_user,
    test_category,
    monkeypatch,
):
    source = io.BytesIO()
    writer = io.StringIO(newline="")
    csv_writer = csv.writer(writer)

    csv_writer.writerow(
        ["category_id", "amount", "currency", "spent_on", "description"]
    )
    csv_writer.writerow(
        [str(test_category.id), "100.00", "PKR", "2026-12-01", "Food"]
    )
    csv_writer.writerow(
        [str(test_category.id), "200.00", "PKR", "2026-12-02", "Transport"]
    )

    source.write(writer.getvalue().encode("utf-8"))
    source.seek(0)

    async def fake_download(*, key, destination, chunk_size=1024 * 1024):
        destination.write(source.read())
        destination.seek(0)
        return destination.tell()

    async def fake_upload(*, key, file_obj, content_type):
        return None

    monkeypatch.setattr(csv_worker, "download_file_to", fake_download)
    monkeypatch.setattr(csv_worker, "upload_file", fake_upload)

    async with test_session_factory() as db:
        job = await create_import_job(
            db,
            user_id=test_user.id,
            original_filename="expenses.csv",
            storage_key=f"imports/{uuid4()}/source.csv",
        )
        job_id = job.id
        await db.commit()

    result = await csv_worker.process_import_batch(
        session_factory=test_session_factory,
    )

    assert result["claimed"] == 1
    assert result["results"][0]["status"] == "completed"

    async with test_session_factory() as db:
        job = await db.get(ImportJob, job_id)

        expenses = list(
            (
                await db.scalars(
                    select(Expense).where(
                        Expense.user_id == test_user.id
                    )
                )
            ).all()
        )

    assert job is not None
    assert job.status == "completed"
    assert job.total_rows == 2
    assert job.processed_rows == 2
    assert job.imported_rows == 2
    assert job.failed_rows == 0
    assert len(expenses) == 2


@pytest.mark.asyncio
async def test_import_worker_records_invalid_rows(
    test_session_factory,
    test_user,
    test_category,
    monkeypatch,
):
    source = io.BytesIO(
        (
            "category_id,amount,currency,spent_on,description\n"
            f"{test_category.id},100.00,PKR,2026-12-01,Valid\n"
            f"{test_category.id},-10.00,PKR,2026-12-02,Invalid\n"
        ).encode("utf-8")
    )

    async def fake_download(*, key, destination, chunk_size=1024 * 1024):
        destination.write(source.read())
        destination.seek(0)
        return 0

    uploaded_reports = []

    async def fake_upload(*, key, file_obj, content_type):
        uploaded_reports.append(file_obj.read())

    monkeypatch.setattr(csv_worker, "download_file_to", fake_download)
    monkeypatch.setattr(csv_worker, "upload_file", fake_upload)

    async with test_session_factory() as db:
        job = await create_import_job(
            db,
            user_id=test_user.id,
            original_filename="partial.csv",
            storage_key=f"imports/{uuid4()}/source.csv",
        )
        job_id = job.id
        await db.commit()

    result = await csv_worker.process_import_batch(
        session_factory=test_session_factory,
    )

    assert result["results"][0]["status"] == "completed"
    assert len(uploaded_reports) == 1
    assert b"row_number" in uploaded_reports[0]
    assert b"Invalid" in uploaded_reports[0]

    async with test_session_factory() as db:
        job = await db.get(ImportJob, job_id)

    assert job is not None
    assert job.processed_rows == 2
    assert job.imported_rows == 1
    assert job.failed_rows == 1
    assert job.error_report_key is not None


@pytest.mark.asyncio
async def test_import_worker_rejects_another_users_category(
    test_session_factory,
    test_user,
    other_category,
    monkeypatch,
):
    source = io.BytesIO(
        (
            "category_id,amount,currency,spent_on\n"
            f"{other_category.id},100.00,PKR,2026-12-01\n"
        ).encode("utf-8")
    )

    async def fake_download(*, key, destination, chunk_size=1024 * 1024):
        destination.write(source.read())
        destination.seek(0)
        return 0

    async def fake_upload(*, key, file_obj, content_type):
        return None

    monkeypatch.setattr(csv_worker, "download_file_to", fake_download)
    monkeypatch.setattr(csv_worker, "upload_file", fake_upload)

    async with test_session_factory() as db:
        job = await create_import_job(
            db,
            user_id=test_user.id,
            original_filename="foreign-category.csv",
            storage_key=f"imports/{uuid4()}/source.csv",
        )
        job_id = job.id
        await db.commit()

    await csv_worker.process_import_batch(
        session_factory=test_session_factory,
    )

    async with test_session_factory() as db:
        job = await db.get(ImportJob, job_id)

    assert job is not None
    assert job.status == "completed"
    assert job.imported_rows == 0
    assert job.failed_rows == 1