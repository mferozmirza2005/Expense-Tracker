from datetime import date
from decimal import Decimal
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


async def test_create_expense_persists_and_returns_expected_fields(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    payload = {
        "category_id": str(test_category.id),
        "amount": "1234.50",
        "currency": "USD",
        "spent_on": "2026-10-15",
        "description": "  Team lunch  ",
    }

    response = await client.post(
        "/api/v1/expenses",
        json=payload,
        headers=auth_headers,
    )

    assert response.status_code == 201
    assert response.headers["ETag"] == '"1"'

    body = response.json()
    expense_id = UUID(body["id"])
    assert body["category_id"] == str(test_category.id)
    assert body["amount"] == "1234.50"
    assert Decimal(body["amount"]) == Decimal("1234.50")
    assert body["currency"] == "USD"
    assert body["spent_on"] == "2026-10-15"
    assert body["description"] == "Team lunch"
    assert body["receipt_key"] is None
    assert body["version"] == 1
    assert body["created_at"] is not None
    assert body["updated_at"] is not None

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense_id)
    )
    assert persisted is not None
    assert persisted.user_id == test_user.id
    assert persisted.category_id == test_category.id
    assert persisted.amount == Decimal("1234.50")
    assert persisted.currency == "USD"
    assert persisted.spent_on == date(2026, 10, 15)
    assert persisted.description == "Team lunch"
    assert persisted.version == 1


async def test_create_expense_without_description_persists_null(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    payload = {
        "category_id": str(test_category.id),
        "amount": "99.05",
        "currency": "PKR",
        "spent_on": "2026-10-01",
    }

    response = await client.post(
        "/api/v1/expenses",
        json=payload,
        headers=auth_headers,
    )

    assert response.status_code == 201
    assert response.headers["ETag"] == '"1"'

    body = response.json()
    assert body["amount"] == "99.05"
    assert body["description"] is None

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == UUID(body["id"]))
    )
    assert persisted is not None
    assert persisted.user_id == test_user.id
    assert persisted.amount == Decimal("99.05")
    assert persisted.description is None
