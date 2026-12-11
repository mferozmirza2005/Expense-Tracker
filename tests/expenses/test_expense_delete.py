import uuid
from collections.abc import Callable, Coroutine
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


async def test_delete_own_expense_returns_204_and_removes_from_db(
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
    )

    delete_response = await client.delete(
        f"/api/v1/expenses/{expense.id}",
        headers=auth_headers,
    )

    assert delete_response.status_code == 204
    assert delete_response.content == b""

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is None

    get_response = await client.get(
        f"/api/v1/expenses/{expense.id}",
        headers=auth_headers,
    )
    assert get_response.status_code == 404
    assert get_response.json()["error"]["code"] == "EXPENSE_NOT_FOUND"


async def test_delete_nonexistent_expense_returns_404(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    response = await client.delete(
        f"/api/v1/expenses/{uuid.uuid4()}",
        headers=auth_headers,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EXPENSE_NOT_FOUND"
