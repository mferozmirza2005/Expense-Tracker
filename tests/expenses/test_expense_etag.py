from collections.abc import Callable, Coroutine
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


async def test_patch_without_if_match_returns_428_and_does_not_modify_db(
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
        description="Initial",
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "200.00"},
        headers=auth_headers,
    )

    assert response.status_code == 428
    assert response.json()["error"]["code"] == "PRECONDITION_REQUIRED"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("100.00")
    assert persisted.version == 1


@pytest.mark.parametrize(
    "bad_etag",
    [
        "",
        "   ",
        "abc",
        '"abc"',
        '"1',
        '1"',
        "0",
        '"0"',
        "-1",
        '"-1"',
        "1.5",
        "*",
    ],
)
async def test_patch_with_malformed_if_match_returns_400(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
    bad_etag: str,
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "200.00"},
        headers={**auth_headers, "If-Match": bad_etag},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_ETAG"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("100.00")
    assert persisted.version == 1


@pytest.mark.parametrize("weak_etag", ['W/"1"', "W/1", 'w/"1"'])
async def test_patch_with_weak_etag_returns_400(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
    weak_etag: str,
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "200.00"},
        headers={**auth_headers, "If-Match": weak_etag},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_ETAG"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("100.00")
    assert persisted.version == 1


async def test_etag_roundtrip_and_stale_version_rejection(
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
        description="v1",
    )

    get_v1 = await client.get(
        f"/api/v1/expenses/{expense.id}",
        headers=auth_headers,
    )
    assert get_v1.status_code == 200
    etag_v1 = get_v1.headers["ETag"]
    assert etag_v1 == '"1"'

    # First client updates using initial ETag "1".
    patch_v2 = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "150.00", "description": "v2"},
        headers={**auth_headers, "If-Match": etag_v1},
    )
    assert patch_v2.status_code == 200
    assert patch_v2.headers["ETag"] == '"2"'
    assert patch_v2.json()["version"] == 2

    # Second client with stale ETag "1" must fail with 412 and not overwrite v2.
    stale_patch = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "999.00", "description": "stale overwrite"},
        headers={**auth_headers, "If-Match": etag_v1},
    )
    assert stale_patch.status_code == 412
    assert stale_patch.json()["error"]["code"] == "STALE_EXPENSE_VERSION"

    # Future version mismatch (e.g., "99") also returns 412.
    future_patch = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "888.00"},
        headers={**auth_headers, "If-Match": '"99"'},
    )
    assert future_patch.status_code == 412
    assert future_patch.json()["error"]["code"] == "STALE_EXPENSE_VERSION"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("150.00")
    assert persisted.description == "v2"
    assert persisted.version == 2
