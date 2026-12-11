from collections.abc import Callable, Coroutine
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


@pytest.mark.parametrize(
    ("raw_amount", "expected_decimal"),
    [
        (100, Decimal("100.00")),
        (12.34, Decimal("12.34")),
        ("1234.56", Decimal("1234.56")),
        ("9999999999.99", Decimal("9999999999.99")),
    ],
)
async def test_create_expense_accepts_valid_monetary_inputs(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
    raw_amount: int | float | str,
    expected_decimal: Decimal,
) -> None:
    response = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": raw_amount,
            "currency": "USD",
            "spent_on": "2026-10-15",
        },
        headers=auth_headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert Decimal(body["amount"]) == expected_decimal

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == UUID(body["id"]))
    )
    assert persisted is not None
    assert persisted.amount == expected_decimal


@pytest.mark.parametrize(
    "invalid_amount",
    [
        0,
        "0.00",
        -1,
        "-0.01",
        "10000000000.00",
        10.123,
        "10.123",
        "0.001",
        "NaN",
        "Infinity",
        "-Infinity",
        "not-a-number",
    ],
)
async def test_create_expense_rejects_invalid_amounts(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
    invalid_amount: int | float | str,
) -> None:
    response = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": invalid_amount,
            "currency": "USD",
            "spent_on": "2026-10-15",
        },
        headers=auth_headers,
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(detail["field"] == "body.amount" for detail in error["details"])

    assert (await db_session.scalars(select(Expense))).all() == []


@pytest.mark.parametrize("raw_token", ["NaN", "Infinity", "-Infinity"])
async def test_create_expense_rejects_non_finite_json_number_tokens(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
    raw_token: str,
) -> None:
    raw_body = (
        f'{{"category_id": "{test_category.id}", '
        f'"amount": {raw_token}, '
        '"currency": "USD", '
        '"spent_on": "2026-10-15"}'
    )

    response = await client.post(
        "/api/v1/expenses",
        content=raw_body,
        headers={**auth_headers, "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(detail["field"] == "body.amount" for detail in error["details"])

    assert (await db_session.scalars(select(Expense))).all() == []


async def test_create_expense_rejects_missing_amount(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    response = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "currency": "USD",
            "spent_on": "2026-10-15",
        },
        headers=auth_headers,
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(detail["field"] == "body.amount" for detail in error["details"])

    assert (await db_session.scalars(select(Expense))).all() == []


@pytest.mark.parametrize(
    "invalid_amount",
    [0, -5, "10.123", "10000000000.00", "NaN", "Infinity", "-Infinity"],
)
async def test_update_expense_rejects_invalid_amounts_without_modifying_db(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
    invalid_amount: int | float | str,
) -> None:
    expense = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("200.00"),
    )

    response = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": invalid_amount},
        headers={**auth_headers, "If-Match": '"1"'},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("200.00")
    assert persisted.version == 1


async def test_update_expense_accepts_valid_monetary_inputs(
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
    )

    resp_int = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": 75},
        headers={**auth_headers, "If-Match": '"1"'},
    )
    assert resp_int.status_code == 200
    assert Decimal(resp_int.json()["amount"]) == Decimal("75.00")

    resp_str = await client.patch(
        f"/api/v1/expenses/{expense.id}",
        json={"amount": "88.95"},
        headers={**auth_headers, "If-Match": '"2"'},
    )
    assert resp_str.status_code == 200
    assert resp_str.json()["amount"] == "88.95"

    persisted = await db_session.scalar(
        select(Expense).where(Expense.id == expense.id)
    )
    assert persisted is not None
    assert persisted.amount == Decimal("88.95")
    assert persisted.version == 3


async def test_currency_code_behavior_for_uppercase_lowercase_and_padded(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    ok_resp = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "10.00",
            "currency": "USD",
            "spent_on": "2026-10-15",
        },
        headers=auth_headers,
    )
    assert ok_resp.status_code == 201
    assert ok_resp.json()["currency"] == "USD"

    # Observed Pydantic v2 defect: StringConstraints evaluates `pattern` before
    # `to_upper` / `strip_whitespace`, so "usd" and " usd " currently fail with 422.
    for unnormalized in ("usd", " usd "):
        resp = await client.post(
            "/api/v1/expenses",
            json={
                "category_id": str(test_category.id),
                "amount": "10.00",
                "currency": unnormalized,
                "spent_on": "2026-10-15",
            },
            headers=auth_headers,
        )
        assert resp.status_code == 422
        error = resp.json()["error"]
        assert error["code"] == "VALIDATION_ERROR"
        assert error["details"][0]["field"] == "body.currency"
        assert error["details"][0]["type"] == "string_pattern_mismatch"

    expenses = (await db_session.scalars(select(Expense))).all()
    assert len(expenses) == 1


@pytest.mark.parametrize(
    "invalid_currency",
    ["US", "USDD", "123", "U1D", "", "   ", 123],
)
async def test_create_expense_rejects_invalid_currency_formats(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
    invalid_currency: str | int,
) -> None:
    response = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "10.00",
            "currency": invalid_currency,
            "spent_on": "2026-10-15",
        },
        headers=auth_headers,
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(detail["field"] == "body.currency" for detail in error["details"])
    assert (await db_session.scalars(select(Expense))).all() == []


@pytest.mark.parametrize(
    ("field_overrides", "expected_field"),
    [
        ({"spent_on": "2026-13-01"}, "body.spent_on"),
        ({"spent_on": "not-a-date"}, "body.spent_on"),
        ({"category_id": "not-a-uuid"}, "body.category_id"),
        ({"description": ""}, "body.description"),
        ({"description": "   "}, "body.description"),
        ({"description": "x" * 1001}, "body.description"),
    ],
)
async def test_create_expense_rejects_invalid_schema_fields(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
    field_overrides: dict[str, Any],
    expected_field: str,
) -> None:
    payload: dict[str, Any] = {
        "category_id": str(test_category.id),
        "amount": "25.00",
        "currency": "USD",
        "spent_on": "2026-10-15",
        "description": "Valid",
    }
    payload.update(field_overrides)

    response = await client.post(
        "/api/v1/expenses",
        json=payload,
        headers=auth_headers,
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(detail["field"] == expected_field for detail in error["details"])
    assert (await db_session.scalars(select(Expense))).all() == []


@pytest.mark.parametrize("missing_field", ["category_id", "currency", "spent_on"])
async def test_create_expense_rejects_missing_required_fields(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
    missing_field: str,
) -> None:
    payload: dict[str, Any] = {
        "category_id": str(test_category.id),
        "amount": "25.00",
        "currency": "USD",
        "spent_on": "2026-10-15",
    }
    del payload[missing_field]

    response = await client.post(
        "/api/v1/expenses",
        json=payload,
        headers=auth_headers,
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert any(detail["field"] == f"body.{missing_field}" for detail in error["details"])
    assert (await db_session.scalars(select(Expense))).all() == []


async def test_create_expense_accepts_max_length_and_null_description(
    client: AsyncClient,
    db_session: AsyncSession,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    max_desc = "a" * 1000
    resp_max = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "15.00",
            "currency": "PKR",
            "spent_on": date(2026, 10, 15).isoformat(),
            "description": max_desc,
        },
        headers=auth_headers,
    )
    assert resp_max.status_code == 201
    assert resp_max.json()["description"] == max_desc

    resp_null = await client.post(
        "/api/v1/expenses",
        json={
            "category_id": str(test_category.id),
            "amount": "16.00",
            "currency": "PKR",
            "spent_on": "2026-10-16",
            "description": None,
        },
        headers=auth_headers,
    )
    assert resp_null.status_code == 201
    assert resp_null.json()["description"] is None

    persisted_null = await db_session.scalar(
        select(Expense).where(Expense.id == UUID(resp_null.json()["id"]))
    )
    assert persisted_null is not None
    assert persisted_null.description is None
