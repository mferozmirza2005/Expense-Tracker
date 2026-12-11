from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.exchange_rate import ExchangeRate
from app.db.models.user import User
from app.services.report_service import get_monthly_report


async def test_monthly_report_calculates_spending_and_budget(
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    category_factory,
    expense_factory,
) -> None:
    empty_category = await category_factory(
        user_id=test_user.id,
        name="Transport",
        monthly_budget=Decimal("1000.00"),
    )

    db_session.add_all([
        ExchangeRate(
            currency="PKR",
            rate_to_usd=Decimal("0.00360000"),
            valid_on=date(2026, 8, 1),
        ),
        ExchangeRate(
            currency="USD",
            rate_to_usd=Decimal("1.00000000"),
            valid_on=date(2026, 8, 1),
        ),
    ])
    await db_session.commit()

    await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("1000.00"),
        currency="PKR",
        spent_on=date(2026, 10, 10),
    )

    await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("500.00"),
        currency="PKR",
        spent_on=date(2026, 9, 10),
    )

    await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("1.00"),
        currency="USD",
        spent_on=date(2026, 10, 15),
    )

    report = await get_monthly_report(
        db_session,
        user_id=test_user.id,
        year=2026,
        month=10,
    )

    assert report.year == 2026
    assert report.month == 10
    assert report.base_currency == "PKR"

    assert report.total_spend == Decimal("1277.78")
    assert report.previous_month_total_spend == Decimal("500.00")

    assert report.change_amount == (
        report.total_spend - report.previous_month_total_spend
    )

    assert len(report.categories) == 2

    groceries = next(
        category
        for category in report.categories
        if category.category_id == test_category.id
    )

    assert groceries.current_month_spend == report.total_spend
    assert groceries.previous_month_spend == Decimal("500.00")
    assert groceries.budget_used_percent == Decimal("127.78")

    transport = next(
        category
        for category in report.categories
        if category.category_id == empty_category.id
    )

    assert transport.current_month_spend == Decimal("0.00")
    assert transport.previous_month_spend == Decimal("0.00")


async def test_monthly_report_rejects_missing_exchange_rates(
    db_session: AsyncSession,
    test_user: User,
    test_category: Category,
    expense_factory,
) -> None:
    await expense_factory(
        user_id=test_user.id,
        category_id=test_category.id,
        amount=Decimal("100.00"),
        currency="USD",
        spent_on=date(2026, 10, 10),
    )

    with pytest.raises(HTTPException) as exc_info:
        await get_monthly_report(
            db_session,
            user_id=test_user.id,
            year=2026,
            month=10,
        )

    assert exc_info.value.status_code == 422
    assert "exchange rates are missing" in exc_info.value.detail["message"]
    assert exc_info.value.detail["current_month_missing_rates"] == 1


async def test_monthly_report_returns_404_without_categories(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await get_monthly_report(
            db_session,
            user_id=test_user.id,
            year=2026,
            month=10,
        )

    assert exc_info.value.status_code == 404
