import uuid
from collections.abc import Callable, Coroutine
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.user import User


async def test_list_expenses_sorts_by_spent_on_desc_then_id_desc(
    client: AsyncClient,
    test_session_factory: async_sessionmaker[AsyncSession],
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    low_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    high_id = uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")
    older_id = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    newer_id = uuid.UUID("11111111-1111-1111-1111-111111111111")

    async with test_session_factory() as session:
        session.add_all(
            [
                Expense(
                    id=low_id,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("10.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 15),
                ),
                Expense(
                    id=high_id,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("20.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 15),
                ),
                Expense(
                    id=older_id,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("30.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 14),
                ),
                Expense(
                    id=newer_id,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("40.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 16),
                ),
            ]
        )
        await session.commit()

    response = await client.get("/api/v1/expenses", headers=auth_headers)

    assert response.status_code == 200
    returned_ids = [item["id"] for item in response.json()["items"]]
    assert returned_ids == [
        str(newer_id),
        str(high_id),
        str(low_id),
        str(older_id),
    ]


async def test_list_expenses_filters_and_isolates_users(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    test_category: Category,
    other_category: Category,
    auth_headers: dict[str, str],
    category_factory: Callable[..., Coroutine[Any, Any, Category]],
    expense_factory: Callable[..., Coroutine[Any, Any, Expense]],
) -> None:
    second_cat = await category_factory(user_id=test_user.id, name="Transport")

    matching = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
        currency="USD",
        spent_on=date(2026, 10, 15),
    )
    wrong_category = await expense_factory(
        user_id=test_user.id,
        category_id=second_cat.id,
        amount=Decimal("100.00"),
        currency="USD",
        spent_on=date(2026, 10, 15),
    )
    wrong_currency = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
        currency="EUR",
        spent_on=date(2026, 10, 15),
    )
    before_range = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
        currency="USD",
        spent_on=date(2026, 10, 9),
    )
    after_range = await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
        currency="USD",
        spent_on=date(2026, 10, 21),
    )
    other_users_matching = await expense_factory(
        user_id=other_user.id,
        category_id=other_category.id,
        amount=Decimal("100.00"),
        currency="USD",
        spent_on=date(2026, 10, 15),
    )

    # Filter by category_id
    by_cat = await client.get(
        "/api/v1/expenses",
        params={"category_id": str(second_cat.id)},
        headers=auth_headers,
    )
    assert by_cat.status_code == 200
    assert [i["id"] for i in by_cat.json()["items"]] == [str(wrong_category.id)]

    # Filter by currency (lowercase normalized to uppercase by endpoint)
    by_cur = await client.get(
        "/api/v1/expenses",
        params={"currency": "eur"},
        headers=auth_headers,
    )
    assert by_cur.status_code == 200
    assert [i["id"] for i in by_cur.json()["items"]] == [str(wrong_currency.id)]

    # Filter by date_from and date_to inclusive
    by_date_from = await client.get(
        "/api/v1/expenses",
        params={"date_from": "2026-10-21"},
        headers=auth_headers,
    )
    assert by_date_from.status_code == 200
    assert [i["id"] for i in by_date_from.json()["items"]] == [str(after_range.id)]

    by_date_to = await client.get(
        "/api/v1/expenses",
        params={"date_to": "2026-10-09"},
        headers=auth_headers,
    )
    assert by_date_to.status_code == 200
    assert [i["id"] for i in by_date_to.json()["items"]] == [str(before_range.id)]

    # Combined filters never leak other_user's matching row
    combined = await client.get(
        "/api/v1/expenses",
        params={
            "category_id": str(test_category.id),
            "currency": "usd",
            "date_from": "2026-10-10",
            "date_to": "2026-10-20",
        },
        headers=auth_headers,
    )
    assert combined.status_code == 200
    combined_ids = [i["id"] for i in combined.json()["items"]]
    assert combined_ids == [str(matching.id)]
    assert str(other_users_matching.id) not in combined_ids


async def test_list_expenses_keyset_cursor_pagination_across_pages(
    client: AsyncClient,
    test_session_factory: async_sessionmaker[AsyncSession],
    test_user: User,
    test_category: Category,
    auth_headers: dict[str, str],
) -> None:
    id_1 = uuid.UUID("00000000-0000-0000-0000-000000000001")
    id_2 = uuid.UUID("00000000-0000-0000-0000-000000000002")
    id_3 = uuid.UUID("00000000-0000-0000-0000-000000000003")
    id_4 = uuid.UUID("00000000-0000-0000-0000-000000000004")
    id_5 = uuid.UUID("00000000-0000-0000-0000-000000000005")

    async with test_session_factory() as session:
        session.add_all(
            [
                Expense(
                    id=id_5,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("50.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 20),
                ),
                Expense(
                    id=id_4,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("40.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 15),
                ),
                Expense(
                    id=id_3,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("30.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 15),
                ),
                Expense(
                    id=id_2,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("20.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 15),
                ),
                Expense(
                    id=id_1,
                    user_id=test_user.id,
                    category_id=test_category.id,
                    amount=Decimal("10.00"),
                    currency="PKR",
                    spent_on=date(2026, 10, 10),
                ),
            ]
        )
        await session.commit()

    page_1 = await client.get(
        "/api/v1/expenses",
        params={"limit": 2},
        headers=auth_headers,
    )
    assert page_1.status_code == 200
    p1_items = page_1.json()["items"]
    assert [item["id"] for item in p1_items] == [str(id_5), str(id_4)]

    # Page 2 resumes cleanly inside the same spent_on tie group (2026-10-15).
    page_2 = await client.get(
        "/api/v1/expenses",
        params={
            "limit": 2,
            "cursor": page_1.json()["next_cursor"],
        },
        headers=auth_headers,
    )
    assert page_2.status_code == 200
    p2_items = page_2.json()["items"]
    assert [item["id"] for item in p2_items] == [str(id_3), str(id_2)]

    page_3 = await client.get(
        "/api/v1/expenses",
        params={
            "limit": 2,
            "cursor": page_2.json()["next_cursor"],
        },
        headers=auth_headers,
    )
    assert page_3.status_code == 200
    p3_items = page_3.json()["items"]
    assert [item["id"] for item in p3_items] == [str(id_1)]

    assert page_3.json()["has_more"] is False
    assert page_3.json()["next_cursor"] is None



@pytest.mark.parametrize(
    ("params", "expected_status", "expected_code"),
    [
        ({"cursor": "invalid-token"}, 422, "INVALID_CURSOR"),
        
        (
            {"date_from": "2026-10-20", "date_to": "2026-10-10"},
            422,
            "INVALID_DATE_RANGE",
        ),
        ({"limit": 0}, 422, "VALIDATION_ERROR"),
        ({"limit": 101}, 422, "VALIDATION_ERROR"),
        ({"currency": "US"}, 422, "VALIDATION_ERROR"),
        ({"currency": "USDD"}, 422, "VALIDATION_ERROR"),
        ({"category_id": "not-a-uuid"}, 422, "VALIDATION_ERROR"),
        
        ({"date_from": "not-a-date"}, 422, "VALIDATION_ERROR"),
    ],
)
async def test_list_expenses_rejects_invalid_query_and_cursor_parameters(
    client: AsyncClient,
    auth_headers: dict[str, str],
    params: dict[str, Any],
    expected_status: int,
    expected_code: str,
) -> None:
    response = await client.get(
        "/api/v1/expenses",
        params=params,
        headers=auth_headers,
    )

    assert response.status_code == expected_status
    assert response.json()["error"]["code"] == expected_code
