from uuid import uuid4

import pytest

from app.repositories.import_job import create_import_job
from app.api.v1.endpoints import expense_imports


IMPORT_URL = "/api/v1/expenses/import"
STATUS_URL = "/api/v1/imports"


VALID_CSV = (
    "category_id,amount,currency,spent_on,description\n"
    f"{uuid4()},100.00,PKR,2026-12-01,Food\n"
)


@pytest.mark.asyncio
async def test_upload_valid_csv_creates_import_job(
    client,
    auth_headers,
    test_user,
    monkeypatch,
):
    uploaded = []

    async def fake_upload_file(*, key, file_obj, content_type):
        uploaded.append(
            {
                "key": key,
                "content": file_obj.read(),
                "content_type": content_type,
            }
        )

    monkeypatch.setattr(
        expense_imports,
        "upload_file",
        fake_upload_file,
    )

    response = await client.post(
        IMPORT_URL,
        headers=auth_headers,
        files={
            "file": (
                "expenses.csv",
                VALID_CSV.encode(),
                "text/csv",
            )
        },
    )

    assert response.status_code == 202
    assert len(uploaded) == 1
    assert uploaded[0]["content_type"] == "text/csv"
    assert uploaded[0]["content"] == VALID_CSV.encode()
    assert str(test_user.id) in uploaded[0]["key"]

    data = response.json()
    assert data["id"]
    assert data["original_filename"] == "expenses.csv"
    assert data["status"] == "queued"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "content", "expected_status"),
    [
        ("expenses.txt", b"some text", 400),
        ("expenses.csv", b"", 400),
        (
            "expenses.csv",
            b"\xff\xfe\x00",
            400,
        ),
        (
            "expenses.csv",
            b"amount,currency,spent_on\n100,PKR,2026-12-01\n",
            400,
        ),
        (
            "expenses.csv",
            (
                b"category_id,amount,currency,spent_on,"
                b"category_id\n"
            ),
            400,
        ),
        (
            "expenses.csv",
            (
                b"category_id,amount,currency,spent_on,"
                b"unknown_column\n"
            ),
            400,
        ),
    ],
)
async def test_upload_rejects_invalid_csv(
    client,
    auth_headers,
    filename,
    content,
    expected_status,
):
    response = await client.post(
        IMPORT_URL,
        headers=auth_headers,
        files={
            "file": (filename, content, "text/csv"),
        },
    )

    assert response.status_code == expected_status


@pytest.mark.asyncio
async def test_upload_rejects_missing_required_columns(
    client,
    auth_headers,
):
    content = (
        b"category_id,amount,currency\n"
        b"123,100,PKR\n"
    )

    response = await client.post(
        IMPORT_URL,
        headers=auth_headers,
        files={"file": ("expenses.csv", content, "text/csv")},
    )

    assert response.status_code == 400
    assert (
        "Missing required CSV columns"
        in response.json()["error"]["message"]
    )


@pytest.mark.asyncio
async def test_upload_rejects_unauthenticated_request(client):
    response = await client.post(
        IMPORT_URL,
        files={
            "file": (
                "expenses.csv",
                VALID_CSV.encode(),
                "text/csv",
            )
        },
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_upload_storage_failure_does_not_create_job(
    client,
    auth_headers,
    test_session_factory,
    monkeypatch,
):
    async def failing_upload(*, key, file_obj, content_type):
        raise RuntimeError("Storage unavailable")

    monkeypatch.setattr(
        expense_imports,
        "upload_file",
        failing_upload,
    )

    response = await client.post(
        IMPORT_URL,
        headers=auth_headers,
        files={
            "file": (
                "expenses.csv",
                VALID_CSV.encode(),
                "text/csv",
            )
        },
    )

    assert response.status_code == 500


@pytest.mark.asyncio
async def test_upload_database_failure_deletes_uploaded_file(
    client,
    auth_headers,
    monkeypatch,
):
    uploaded_keys = []
    deleted_keys = []

    async def fake_upload(*, key, file_obj, content_type):
        uploaded_keys.append(key)

    async def fake_create_job(*args, **kwargs):
        raise RuntimeError("Database failure")

    async def fake_delete(*, key):
        deleted_keys.append(key)

    monkeypatch.setattr(expense_imports, "upload_file", fake_upload)
    monkeypatch.setattr(expense_imports, "create_import_job", fake_create_job)
    monkeypatch.setattr(expense_imports, "delete_file", fake_delete)

    response = await client.post(
        IMPORT_URL,
        headers=auth_headers,
        files={
            "file": (
                "expenses.csv",
                VALID_CSV.encode(),
                "text/csv",
            )
        },
    )

    assert response.status_code == 500
    assert len(uploaded_keys) == 1
    assert deleted_keys == uploaded_keys


@pytest.mark.asyncio
async def test_get_import_status_for_owner(
    client,
    auth_headers,
    test_session_factory,
    test_user,
):
    async with test_session_factory() as db:
        job = await create_import_job(
            db,
            user_id=test_user.id,
            original_filename="expenses.csv",
            storage_key=f"imports/{uuid4()}/source.csv",
        )
        job_id = job.id
        await db.commit()

    response = await client.get(
        f"{STATUS_URL}/{job_id}",
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(job_id)
    assert response.json()["status"] == "queued"


@pytest.mark.asyncio
async def test_get_import_status_rejects_another_users_job(
    client,
    auth_headers,
    test_session_factory,
    other_user,
):
    async with test_session_factory() as db:
        job = await create_import_job(
            db,
            user_id=other_user.id,
            original_filename="private.csv",
            storage_key=f"imports/{uuid4()}/source.csv",
        )
        job_id = job.id
        await db.commit()

    response = await client.get(
        f"{STATUS_URL}/{job_id}",
        headers=auth_headers,
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_import_status_rejects_unknown_job(
    client,
    auth_headers,
):
    response = await client.get(
        f"{STATUS_URL}/{uuid4()}",
        headers=auth_headers,
    )

    assert response.status_code == 404
