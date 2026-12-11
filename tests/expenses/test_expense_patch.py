import uuid
from collections.abc import Callable, Coroutine
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


async def test_empty_patch_body_returns_422_and_does_not_modify_db(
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
        json={},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "EMPTY_UPDATE"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.version == 1
    assert persisted.amount == Decimal("100.00")
    assert persisted.description == "Initial"


async def test_patch_only_amount_preserves_other_fields(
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
        amount=Decimal("120.00"),
        currency="USD",
        spent_on=date(2026, 10, 10),
        description="Lunch",
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "245.50"},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["amount"] == "245.50"
    assert body["category_id"] == str(test_category.id)
    assert body["currency"] == "USD"
    assert body["spent_on"] == "2026-10-10"
    assert body["description"] == "Lunch"
    assert body["version"] == 2

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("245.50")
    assert persisted.category_id == test_category.id
    assert persisted.currency == "USD"
    assert persisted.spent_on == date(2026, 10, 10)
    assert persisted.description == "Lunch"
    assert persisted.version == 2


async def test_patch_only_description_preserves_other_fields(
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
        amount=Decimal("310.00"),
        currency="PKR",
        spent_on=date(2026, 10, 11),
        description="Old note",
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"description": "  Updated note  "},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["description"] == "Updated note"
    assert body["amount"] == "310.00"
    assert body["category_id"] == str(test_category.id)
    assert body["currency"] == "PKR"
    assert body["spent_on"] == "2026-10-11"
    assert body["version"] == 2

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.description == "Updated note"
    assert persisted.amount == Decimal("310.00")


async def test_patch_only_category_preserves_other_fields(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    category_factory: Callable[..., Coroutine[Any, Any, Category]],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    new_category = await category_factory(user_id=test_user.id, name="Utilities")
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("90.00"),
        currency="EUR",
        spent_on=date(2026, 10, 12),
        description="Electric bill",
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"category_id": str(new_category.id)},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["category_id"] == str(new_category.id)
    assert body["amount"] == "90.00"
    assert body["currency"] == "EUR"
    assert body["spent_on"] == "2026-10-12"
    assert body["description"] == "Electric bill"
    assert body["version"] == 2

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.category_id == new_category.id
    assert persisted.amount == Decimal("90.00")


async def test_patch_explicit_null_description_clears_description(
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
        amount=Decimal("45.00"),
        description="Will be cleared",
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"description": None},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["description"] is None
    assert body["amount"] == "45.00"
    assert body["version"] == 2

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.description is None
    assert persisted.amount == Decimal("45.00")
    assert persisted.version == 2


@pytest.mark.parametrize(
    "field",
    ["category_id", "amount", "currency", "spent_on"],
)
async def test_patch_explicit_null_for_non_nullable_field_is_rejected(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
    field: str,
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("60.00"),
        currency="PKR",
        spent_on=date(2026, 10, 15),
        description="Keep intact",
    )

    # Include a second valid field to verify no partial update happens when one field is null.
    payload: dict[str, Any] = {field: None, "description": "Should not persist"}

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json=payload,
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_NULL_VALUE"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.category_id == test_category.id
    assert persisted.amount == Decimal("60.00")
    assert persisted.currency == "PKR"
    assert persisted.spent_on == date(2026, 10, 15)
    assert persisted.description == "Keep intact"
    assert persisted.version == 1


async def test_patch_nonexistent_expense_returns_404(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    response = await client.patch(
        f"/api/v1/expenses/{uuid.uuid4()}",
        json={"description": "Missing"},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "EXPENSE_NOT_FOUND"
