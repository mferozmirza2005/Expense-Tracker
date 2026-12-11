import uuid
from collections.abc import Callable, Coroutine
from datetime import date
from decimal import Decimal
from typing import Any

from httpx import AsyncClient

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


async def test_get_own_expense_returns_expected_fields_and_etag(
    client: AsyncClient,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("250.75"),
        currency="EUR",
        spent_on=date(2026, 10, 12),
        description="Train ticket",
    )

    response = await client.get(
        f"/api/v1/expenses/{expense.id}",
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.headers["ETag"] == '"1"'

    body = response.json()
    assert body["id"] == str(expense.id)
    assert body["category_id"] == str(test_category.id)
    assert body["amount"] == "250.75"
    assert body["currency"] == "EUR"
    assert body["spent_on"] == "2026-10-12"
    assert body["description"] == "Train ticket"
    assert body["receipt_key"] is None
    assert body["version"] == 1
    assert body["created_at"] is not None
    assert body["updated_at"] is not None


async def test_get_nonexistent_expense_returns_404(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    response = await client.get(
        f"/api/v1/expenses/{uuid.uuid4()}",
        headers=auth_headers,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EXPENSE_NOT_FOUND"


async def test_list_expenses_returns_only_authenticated_users_expenses(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    test_category: Category,
    other_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    own_first = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
        spent_on=date(2026, 10, 10),
        description="Own 1",
    )
    own_second = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("200.00"),
        spent_on=date(2026, 10, 11),
        description="Own 2",
    )
    other_expense = await expense_factory(
        user_id=other_user.id,
        category_id=other_category.id,
        amount=Decimal("999.00"),
        spent_on=date(2026, 10, 12),
        description="Other user secret",
    )

    response = await client.get("/api/v1/expenses", headers=auth_headers)

    assert response.status_code == 200

    body = response.json()
    items = body["items"]
    returned_ids = {item["id"] for item in items}

    assert returned_ids == {str(own_first.id), str(own_second.id)}
    assert str(other_expense.id) not in returned_ids
    assert body["next_cursor"] is None
    assert body["has_more"] is False
