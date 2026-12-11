import uuid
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


@pytest.mark.parametrize(
    ("method", "path_suffix", "json_body"),
    [
        (
            "POST",
            "",
            {
                "category_id": str(uuid.uuid4()),
                "amount": "10.00",
                "currency": "PKR",
                "spent_on": "2026-10-15",
            },
        ),
        ("GET", "", None),
        ("GET", f"/{uuid.uuid4()}", None),
        ("PATCH", f"/{uuid.uuid4()}", {"description": "hack"}),
        ("DELETE", f"/{uuid.uuid4()}", None),
    ],
)
async def test_unauthenticated_requests_are_rejected(
    client: AsyncClient,
    method: str,
    path_suffix: str,
    json_body: dict[str, Any] | None,
) -> None:
    response = await client.request(
        method,
        f"/api/v1/expenses{path_suffix}",
        json=json_body,
    )

    assert response.status_code == 401
    assert response.headers.get("www-authenticate") == "Bearer"


async def test_user_cannot_retrieve_another_users_expense(
    client: AsyncClient,
    other_user: User,
    other_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    others_expense = await expense_factory(
        user_id=other_user.id,
        category_id=other_category.id,
        description="Private expense",
    )

    response = await client.get(
        f"/api/v1/expenses/{others_expense.id}",
        headers=auth_headers,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EXPENSE_NOT_FOUND"


async def test_user_cannot_update_another_users_expense(
    client: AsyncClient,
    db_session: AsyncSession,
    other_user: User,
    other_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    others_expense = await expense_factory(
        user_id=other_user.id,
        category_id=other_category.id,
        amount=Decimal("250.00"),
        description="Unchanged",
    )

    response = await client.patch(
        f"/api/v1/expenses/{others_expense.id}",
        json={"amount": "999.00", "description": "Tampered"},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EXPENSE_NOT_FOUND"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == others_expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("250.00")
    assert persisted.description == "Unchanged"
    assert persisted.version == 1


async def test_user_cannot_delete_another_users_expense(
    client: AsyncClient,
    db_session: AsyncSession,
    other_user: User,
    other_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    others_expense = await expense_factory(
        user_id=other_user.id,
        category_id=other_category.id,
    )

    response = await client.delete(
        f"/api/v1/expenses/{others_expense.id}",
        headers=auth_headers,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EXPENSE_NOT_FOUND"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == others_expense.id)
    )
    assert persisted is not None


async def test_user_listing_excludes_other_users_expenses(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    test_category: Category,
    other_category: Category,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    user_a_expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
    )
    user_b_expense = await expense_factory(
        user_id=other_user.id,
        category_id=other_category.id,
    )

    resp_a = await client.get("/api/v1/expenses", headers=auth_headers)
    resp_b = await client.get("/api/v1/expenses", headers=other_auth_headers)

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200

    items_a = resp_a.json()["items"]
    items_b = resp_b.json()["items"]

    assert [item["id"] for item in items_a] == [str(user_a_expense.id)]
    assert [item["id"] for item in items_b] == [str(user_b_expense.id)]


async def test_create_expense_rejects_other_users_or_nonexistent_category(
    client: AsyncClient,
    db_session: AsyncSession,
    other_category: Category,
    auth_headers: dict[str, str],
) -> None:
    for invalid_category_id in (other_category.id, uuid.uuid4()):
        response = await client.post(
            "/api/v1/expenses",
            json={
                "category_id": str(invalid_category_id),
                "amount": "75.00",
                "currency": "PKR",
                "spent_on": "2026-10-15",
            },
            headers=auth_headers,
        )

        assert response.status_code == 404
        assert response.json()["error"]["code"] == "CATEGORY_NOT_FOUND"

    expenses = (await db_session.scalars(select(Expense))).all()
    assert expenses == []


async def test_update_expense_rejects_other_users_or_nonexistent_category(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    other_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
    )

    for invalid_category_id in (other_category.id, uuid.uuid4()):
        response = await client.patch(
            f"/api/v1/expenses/{expense.id}",
            json={"category_id": str(invalid_category_id)},
            headers={**auth_headers, "If-Match": '"1"'},
        )

        assert response.status_code == 404
        assert response.json()["error"]["code"] == "CATEGORY_NOT_FOUND"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.category_id == test_category.id
    assert persisted.version == 1
