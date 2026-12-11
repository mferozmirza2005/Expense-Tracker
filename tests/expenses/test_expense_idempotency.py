from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.idempotency import IdempotencyRecord
from app.db.models.user import User
import app.services.expense_service as expense_service


async def test_newly_created_idempotency_record_has_exact_24h_expiration(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    response = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "125.00",
            "currency": "USD",
            "spent_on": "2026-10-15",
            "description": "TTL check",
        },
        headers={**auth_headers, "Idempotency-Key": "ttl-check-key"},
    )

    assert response.status_code == 201
    record = await db_session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == test_user.id,
            IdempotencyRecord.idempotency_key == "ttl-check-key",
        )
    )
    assert record is not None
    assert record.created_at.tzinfo is not None
    assert record.expires_at.tzinfo is not None
    assert record.expires_at - record.created_at == timedelta(hours=24)


async def test_idempotency_expiration_boundary_active_before_and_expired_at_boundary(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_t0 = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(expense_service, "utc_now", lambda: fixed_t0)

    payload_v1 = {
        "category_id": str(test_category.id),
        "amount": "100.00",
        "currency": "USD",
        "spent_on": "2026-10-15",
        "description": "First run",
    }
    headers = {**auth_headers, "Idempotency-Key": "boundary-key"}

    first_resp = await client.post("/api/v1/expenses", json=payload_v1, headers=headers)
    assert first_resp.status_code == 201
    first_id = first_resp.json()["id"]

    # 1 microsecond before expiration: expires_at > current_time -> still active.
    just_before_expiry = fixed_t0 + timedelta(hours=24) - timedelta(microseconds=1)
    monkeypatch.setattr(expense_service, "utc_now", lambda: just_before_expiry)

    active_replay = await client.post("/api/v1/expenses", json=payload_v1, headers=headers)
    assert active_replay.status_code == 201
    assert active_replay.json()["id"] == first_id

    # Exactly at expiration: expires_at <= current_time -> expired and reusable,
    # even with a different payload.
    exact_expiry = fixed_t0 + timedelta(hours=24)
    monkeypatch.setattr(expense_service, "utc_now", lambda: exact_expiry)

    payload_v2 = {
        "category_id": str(test_category.id),
        "amount": "250.00",
        "currency": "USD",
        "spent_on": "2026-10-16",
        "description": "Reused at exact boundary",
    }
    reused_resp = await client.post("/api/v1/expenses", json=payload_v2, headers=headers)
    assert reused_resp.status_code == 201
    assert reused_resp.json()["id"] != first_id
    assert reused_resp.json()["amount"] == "250.00"

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 2

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == test_user.id,
                IdempotencyRecord.idempotency_key == "boundary-key",
            )
        )
    ).all()
    assert len(records) == 1
    assert records[0].created_at == exact_expiry
    assert records[0].expires_at == exact_expiry + timedelta(hours=24)
    assert UUID(records[0].response_body["id"]) == UUID(reused_resp.json()["id"])


async def test_expired_idempotency_record_in_db_can_be_reused_without_cleanup(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    headers = {**auth_headers, "Idempotency-Key": "stale-db-key"}
    first_resp = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "40.00",
            "currency": "PKR",
            "spent_on": "2026-10-10",
            "description": "Old",
        },
        headers=headers,
    )
    assert first_resp.status_code == 201

    record = await db_session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == test_user.id,
            IdempotencyRecord.idempotency_key == "stale-db-key",
        )
    )
    assert record is not None
    record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db_session.commit()

    second_resp = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "80.00",
            "currency": "PKR",
            "spent_on": "2026-10-11",
            "description": "New after expiry",
        },
        headers=headers,
    )
    assert second_resp.status_code == 201
    assert second_resp.json()["id"] != first_resp.json()["id"]
    assert Decimal(second_resp.json()["amount"]) == Decimal("80.00")

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 2

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == test_user.id,
                IdempotencyRecord.idempotency_key == "stale-db-key",
            )
        )
    ).all()
    assert len(records) == 1
    assert records[0].expires_at > datetime.now(timezone.utc)


async def test_missing_idempotency_key_creates_expense_without_idempotency_record(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    payload = {
        "category_id": str(test_category.id),
        "amount": "15.00",
        "currency": "PKR",
        "spent_on": "2026-10-15",
    }

    r1 = await client.post("/api/v1/expenses", json=payload, headers=auth_headers)
    r2 = await client.post("/api/v1/expenses", json=payload, headers=auth_headers)

    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["id"] != r2.json()["id"]
    assert len((await db_session.scalars(select(Expense))).all()) == 2
    assert (await db_session.scalars(select(IdempotencyRecord))).all() == []


@pytest.mark.parametrize(
    "invalid_key",
    ["", "   ", "\t  ", "k" * 256],
)
async def test_invalid_idempotency_key_headers_return_422(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
    invalid_key: str,
) -> None:
    response = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "25.00",
            "currency": "USD",
            "spent_on": "2026-10-15",
        },
        headers={**auth_headers, "Idempotency-Key": invalid_key},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert (await db_session.scalars(select(Expense))).all() == []
    assert (await db_session.scalars(select(IdempotencyRecord))).all() == []


async def test_valid_and_max_length_idempotency_keys_preserve_exact_identity(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    payload = {
        "category_id": str(test_category.id),
        "amount": "30.00",
        "currency": "USD",
        "spent_on": "2026-10-15",
    }

    max_len_key = "k" * 255
    r_max = await client.post(
        "/api/v1/expenses",
        json=payload,
        headers={**auth_headers, "Idempotency-Key": max_len_key},
    )
    assert r_max.status_code == 201

    # Keys differing only by leading/trailing whitespace remain distinct keys.
    r_padded = await client.post(
        "/api/v1/expenses",
        json=payload,
        headers={**auth_headers, "Idempotency-Key": " exact-key "},
    )
    r_unpadded = await client.post(
        "/api/v1/expenses",
        json=payload,
        headers={**auth_headers, "Idempotency-Key": "exact-key"},
    )
    assert r_padded.status_code == 201
    assert r_unpadded.status_code == 201
    assert r_padded.json()["id"] != r_unpadded.json()["id"]

    records = (await db_session.scalars(select(IdempotencyRecord))).all()
    assert {r.idempotency_key for r in records} == {
        max_len_key,
        " exact-key ",
        "exact-key",
    }
