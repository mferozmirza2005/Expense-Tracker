from collections.abc import Callable, Coroutine
from datetime import date
from decimal import Decimal
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


async def test_update_own_expense_persists_changes_and_increments_version(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    category_factory: Callable[..., Coroutine[Any, Any, Category]],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    second_category = await category_factory(user_id=test_user.id, name="Dining")
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("400.00"),
        currency="PKR",
        spent_on=date(2026, 10, 5),
        description="Original description",
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={
            "category_id": str(second_category.id),
            "amount": "550.25",
            "description": "Updated dinner",
        },
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 200
    assert response.headers["ETag"] == '"2"'

    body = response.json()
    assert body["id"] == str(expense.id)
    assert body["category_id"] == str(second_category.id)
    assert body["amount"] == "550.25"
    assert body["currency"] == "PKR"
    assert body["spent_on"] == "2026-10-05"
    assert body["description"] == "Updated dinner"
    assert body["version"] == 2

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.category_id == second_category.id
    assert persisted.amount == Decimal("550.25")
    assert persisted.currency == "PKR"
    assert persisted.spent_on == date(2026, 10, 5)
    assert persisted.description == "Updated dinner"
    assert persisted.version == 2

    get_response = await client.get(
        f"/api/v1/expenses/{expense.id}",
        headers=auth_headers,
    )
    assert get_response.status_code == 200
    assert get_response.headers["ETag"] == '"2"'
    assert get_response.json()["version"] == 2
