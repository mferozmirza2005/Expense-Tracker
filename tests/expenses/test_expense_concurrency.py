import asyncio
from collections.abc import Callable, Coroutine
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.idempotency import IdempotencyRecord
from app.db.models.user import User
from app.schemas.expense import ExpenseCreateRequest
from app.services.expense_service import create_user_expense
from app.services.idempotency_service import generate_request_hash


async def test_idempotency_replay_returns_original_response_without_duplicate(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    payload = {
        "category_id": str(test_category.id),
        "amount": "320.50",
        "currency": "USD",
        "spent_on": "2026-10-15",
        "description": "Idempotent lunch",
    }
    headers = {**auth_headers, "Idempotency-Key": "idem-replay-1"}

    first_resp = await client.post("/api/v1/expenses", json=payload, headers=headers)
    second_resp = await client.post("/api/v1/expenses", json=payload, headers=headers)

    assert first_resp.status_code == 201
    assert second_resp.status_code == 201
    assert first_resp.headers["ETag"] == '"1"'
    assert second_resp.headers["ETag"] == '"1"'
    assert first_resp.json() == second_resp.json()

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 1
    assert expenses[0].id == UUID(first_resp.json()["id"])

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(IdempotencyRecord.user_id == test_user.id)
        )
    ).all()
    assert len(records) == 1
    assert records[0].idempotency_key == "idem-replay-1"


async def test_idempotency_key_with_different_payload_returns_422(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    headers = {**auth_headers, "Idempotency-Key": "idem-mismatch-1"}
    original_payload = {
        "category_id": str(test_category.id),
        "amount": "100.00",
        "currency": "PKR",
        "spent_on": "2026-10-15",
        "description": "Original",
    }
    different_payload = {
        "category_id": str(test_category.id),
        "amount": "200.00",
        "currency": "PKR",
        "spent_on": "2026-10-15",
        "description": "Modified",
    }

    first_resp = await client.post(
        "/api/v1/expenses",
        json=original_payload,
        headers=headers,
    )
    assert first_resp.status_code == 201

    mismatch_resp = await client.post(
        "/api/v1/expenses",
        json=different_payload,
        headers=headers,
    )
    assert mismatch_resp.status_code == 422
    assert mismatch_resp.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 1
    assert expenses[0].amount == Decimal("100.00")

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(IdempotencyRecord.user_id == test_user.id)
        )
    ).all()
    assert len(records) == 1


async def test_same_idempotency_key_is_isolated_per_user(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    other_user: User,
    test_category: Category,
    other_category: Category,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    shared_key = "shared-client-key-1"

    resp_a = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "50.00",
            "currency": "PKR",
            "spent_on": "2026-10-15",
            "description": "User A expense",
        },
        headers={**auth_headers, "Idempotency-Key": shared_key},
    )
    resp_b = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(other_category.id),
            "amount": "75.00",
            "currency": "USD",
            "spent_on": "2026-10-15",
            "description": "User B expense",
        },
        headers={**other_auth_headers, "Idempotency-Key": shared_key},
    )

    assert resp_a.status_code == 201
    assert resp_b.status_code == 201
    assert resp_a.json()["id"] != resp_b.json()["id"]

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 2

    records = (await db_session.scalars(select(IdempotencyRecord))).all()
    assert len(records) == 2
    assert {record.user_id for record in records} == {test_user.id, other_user.id}


async def test_concurrent_idempotent_requests_create_single_expense(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    payload = {
        "category_id": str(test_category.id),
        "amount": "450.00",
        "currency": "USD",
        "spent_on": "2026-10-15",
        "description": "Concurrent create",
    }
    headers = {**auth_headers, "Idempotency-Key": "concurrent-idem-key"}

    responses = await asyncio.gather(
        *(
            client.post("/api/v1/expenses", json=payload, headers=headers)
            for _ in range(5)
        )
    )

    assert all(resp.status_code == 201 for resp in responses)
    bodies = [resp.json() for resp in responses]
    created_ids = {body["id"] for body in bodies}
    assert len(created_ids) == 1
    assert all(body == bodies[0] for body in bodies)

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 1
    assert expenses[0].id == UUID(bodies[0]["id"])
    assert expenses[0].amount == Decimal("450.00")

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(IdempotencyRecord.user_id == test_user.id)
        )
    ).all()
    assert len(records) == 1


async def test_concurrent_same_key_different_payloads_creates_only_one_expense(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    headers = {**auth_headers, "Idempotency-Key": "concurrent-mismatch-key"}
    payload_a = {
        "category_id": str(test_category.id),
        "amount": "111.00",
        "currency": "PKR",
        "spent_on": "2026-10-15",
        "description": "Payload A",
    }
    payload_b = {
        "category_id": str(test_category.id),
        "amount": "222.00",
        "currency": "PKR",
        "spent_on": "2026-10-15",
        "description": "Payload B",
    }

    resp_a, resp_b = await asyncio.gather(
        client.post("/api/v1/expenses", json=payload_a, headers=headers),
        client.post("/api/v1/expenses", json=payload_b, headers=headers),
    )

    statuses = sorted([resp_a.status_code, resp_b.status_code])
    assert statuses == [201, 422]

    winner = resp_a if resp_a.status_code == 201 else resp_b
    loser = resp_b if resp_a.status_code == 201 else resp_a
    assert loser.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 1
    assert expenses[0].id == UUID(winner.json()["id"])
    assert expenses[0].amount == Decimal(winner.json()["amount"])


async def test_concurrent_optimistic_locking_allows_only_one_update(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
        description="Initial v1",
    )

    resp_a, resp_b = await asyncio.gather(
        client.patch(
            f"/api/v1/expenses/{expense.id}",
            json={"amount": "200.00", "description": "Winner A"},
            headers={**auth_headers, "If-Match": '"1"'},
        ),
        client.patch(
            f"/api/v1/expenses/{expense.id}",
            json={"amount": "300.00", "description": "Winner B"},
            headers={**auth_headers, "If-Match": '"1"'},
        ),
    )

    statuses = sorted([resp_a.status_code, resp_b.status_code])
    assert statuses == [200, 412]

    winner = resp_a if resp_a.status_code == 200 else resp_b
    loser = resp_b if resp_a.status_code == 200 else resp_a

    assert winner.headers["ETag"] == '"2"'
    assert winner.json()["version"] == 2
    assert loser.json()["error"]["code"] == "STALE_EXPENSE_VERSION"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.version == 2
    assert persisted.amount == Decimal(winner.json()["amount"])
    assert persisted.description == winner.json()["description"]


async def test_five_way_concurrent_optimistic_locking_allows_exactly_one_winner(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("50.00"),
        description="Initial v1",
    )

    responses = await asyncio.gather(
        *(
            client.patch(
                f"/api/v1/expenses/{expense.id}",
                json={
                    "amount": f"{100 + idx}.00",
                    "description": f"Candidate {idx}",
                },
                headers={**auth_headers, "If-Match": '"1"'},
            )
            for idx in range(5)
        )
    )

    winners = [r for r in responses if r.status_code == 200]
    losers = [r for r in responses if r.status_code == 412]

    assert len(winners) == 1
    assert len(losers) == 4
    assert winners[0].headers["ETag"] == '"2"'
    assert all(r.json()["error"]["code"] == "STALE_EXPENSE_VERSION" for r in losers)

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.version == 2
    assert persisted.amount == Decimal(winners[0].json()["amount"])
    assert persisted.description == winners[0].json()["description"]


async def test_concurrent_expired_key_reuse_same_payload_creates_one_new_expense(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    key = "concurrent-expired-same-key"
    initial_resp = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "50.00",
            "currency": "USD",
            "spent_on": "2026-10-01",
            "description": "Before expiry",
        },
        headers={**auth_headers, "Idempotency-Key": key},
    )
    assert initial_resp.status_code == 201
    old_expense_id = initial_resp.json()["id"]

    old_record = await db_session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == test_user.id,
            IdempotencyRecord.idempotency_key == key,
        )
    )
    assert old_record is not None
    old_expired_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    old_record.expires_at = old_expired_at
    await db_session.commit()

    new_payload = {
        "category_id": str(test_category.id),
        "amount": "175.25",
        "currency": "USD",
        "spent_on": "2026-10-18",
        "description": "After expiry",
    }
    expected_hash = generate_request_hash(new_payload)

    responses = await asyncio.gather(
        *(
            client.post(
                "/api/v1/expenses",
                json=new_payload,
                headers={**auth_headers, "Idempotency-Key": key},
            )
            for _ in range(5)
        )
    )

    assert all(r.status_code == 201 for r in responses)
    assert all(r.headers["ETag"] == '"1"' for r in responses)
    bodies = [r.json() for r in responses]
    assert len({b["id"] for b in bodies}) == 1
    assert bodies[0]["id"] != old_expense_id
    assert all(b == bodies[0] for b in bodies)

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 2

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == test_user.id,
                IdempotencyRecord.idempotency_key == key,
            )
        )
    ).all()
    assert len(records) == 1
    assert records[0].request_hash == expected_hash
    assert records[0].expires_at == records[0].created_at + timedelta(hours=24)
    assert records[0].expires_at > datetime.now(timezone.utc)


async def test_concurrent_expired_key_reuse_different_payloads_allows_one_winner(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    key = "concurrent-expired-diff-key"
    initial_resp = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "20.00",
            "currency": "PKR",
            "spent_on": "2026-10-01",
            "description": "Expired initial",
        },
        headers={**auth_headers, "Idempotency-Key": key},
    )
    assert initial_resp.status_code == 201
    old_expense_id = initial_resp.json()["id"]

    old_record = await db_session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == test_user.id,
            IdempotencyRecord.idempotency_key == key,
        )
    )
    assert old_record is not None
    old_record.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db_session.commit()

    payload_a = {
        "category_id": str(test_category.id),
        "amount": "300.00",
        "currency": "PKR",
        "spent_on": "2026-10-19",
        "description": "Candidate A",
    }
    payload_b = {
        "category_id": str(test_category.id),
        "amount": "400.00",
        "currency": "PKR",
        "spent_on": "2026-10-19",
        "description": "Candidate B",
    }

    resp_a, resp_b = await asyncio.gather(
        client.post(
            "/api/v1/expenses",
            json=payload_a,
            headers={**auth_headers, "Idempotency-Key": key},
        ),
        client.post(
            "/api/v1/expenses",
            json=payload_b,
            headers={**auth_headers, "Idempotency-Key": key},
        ),
    )

    assert sorted([resp_a.status_code, resp_b.status_code]) == [201, 422]
    winner = resp_a if resp_a.status_code == 201 else resp_b
    loser = resp_b if resp_a.status_code == 201 else resp_a
    winning_payload = payload_a if resp_a.status_code == 201 else payload_b

    assert winner.headers["ETag"] == '"1"'
    assert winner.json()["id"] != old_expense_id
    assert loser.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 2

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == test_user.id,
                IdempotencyRecord.idempotency_key == key,
            )
        )
    ).all()
    assert len(records) == 1
    assert records[0].request_hash == generate_request_hash(winning_payload)
    assert records[0].response_body["id"] == winner.json()["id"]
    assert records[0].expires_at == records[0].created_at + timedelta(hours=24)


async def test_independent_sessions_serialize_with_barrier_on_expired_key(
    test_session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
) -> None:
    key = "barrier-expired-key"
    async with test_session_factory() as seed_session:
        await create_user_expense(
            seed_session,
            user=test_user,
            data=ExpenseCreateRequest(
                category_id=test_category.id,
                amount=Decimal("10.00"),
                currency="USD",
                spent_on=date(2026, 10, 1),
                description="Initial",
            ),
            idempotency_key=key,
        )

    old_record = await db_session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == test_user.id,
            IdempotencyRecord.idempotency_key == key,
        )
    )
    assert old_record is not None
    old_record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    await db_session.commit()

    barrier = asyncio.Barrier(2)
    req_data = ExpenseCreateRequest(
        category_id=test_category.id,
        amount=Decimal("99.99"),
        currency="USD",
        spent_on=date(2026, 10, 20),
        description="Barrier coordinated reuse",
    )

    async def _worker() -> dict[str, Any]:
        async with test_session_factory() as session:
            session_user = await session.scalar(
                select(User).where(User.id == test_user.id)
            )
            assert session_user is not None
            await barrier.wait()
            return await create_user_expense(
                session,
                user=session_user,
                data=req_data,
                idempotency_key=key,
            )

    res_1, res_2 = await asyncio.gather(_worker(), _worker())
    assert res_1 == res_2

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 2

    records = (
        await db_session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == test_user.id,
                IdempotencyRecord.idempotency_key == key,
            )
        )
    ).all()
    assert len(records) == 1
    assert records[0].response_body["id"] == res_1["id"]
