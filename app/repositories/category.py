from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    and_,
    case,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense
from app.db.models.exchange_rate import ExchangeRate
from app.db.models.user import User


def get_month_range() -> tuple[date, date]:
    today = date.today()

    month_start = today.replace(day=1)

    if today.month == 12:
        next_month = date(today.year + 1, 1, 1)
    else:
        next_month = date(today.year, today.month + 1, 1)

    return month_start, next_month


async def create_category(
    db: AsyncSession,
    user_id: UUID,
    name: str,
    monthly_budget: Decimal | None,
) -> Category:
    category = Category(
        user_id=user_id,
        name=name,
        monthly_budget=monthly_budget,
    )

    db.add(category)
    await db.flush()
    await db.refresh(category)

    return category


async def get_categories_with_spending(
    db: AsyncSession,
    user: User,
) -> list[tuple[Category, Decimal, int]]:
    month_start, next_month = get_month_range()

    # Latest available exchange rate for the expense currency
    # on or before the expense date.
    expense_rate = (
        select(ExchangeRate.rate_to_usd)
        .where(
            ExchangeRate.currency == Expense.currency,
            ExchangeRate.valid_on <= Expense.spent_on,
        )
        .order_by(ExchangeRate.valid_on.desc())
        .limit(1)
        .correlate(Expense)
        .scalar_subquery()
    )

    # Latest available exchange rate for the user's base currency
    # on or before the expense date.
    base_rate = (
        select(ExchangeRate.rate_to_usd)
        .where(
            ExchangeRate.currency == user.base_currency,
            ExchangeRate.valid_on <= Expense.spent_on,
        )
        .order_by(ExchangeRate.valid_on.desc())
        .limit(1)
        .correlate(Expense)
        .scalar_subquery()
    )

    # Same-currency expenses do not need exchange rates.
    converted_amount = case(
        (
            Expense.currency == user.base_currency,
            Expense.amount,
        ),
        else_=(
            Expense.amount * expense_rate / base_rate
        ),
    )

    missing_rate = case(
        (
            and_(
                Expense.id.is_not(None),
                Expense.currency != user.base_currency,
                or_(
                    expense_rate.is_(None),
                    base_rate.is_(None),
                ),
            ),
            1,
        ),
        else_=0,
    )

    statement = (
        select(
            Category,
            func.coalesce(
                func.sum(converted_amount),
                Decimal("0.00"),
            ).label("current_month_spend"),
            func.coalesce(
                func.sum(missing_rate),
                0,
            ).label("missing_rate_count"),
        )
        .outerjoin(
            Expense,
            and_(
                Expense.category_id == Category.id,
                Expense.user_id == user.id,
                Expense.spent_on >= month_start,
                Expense.spent_on < next_month,
            ),
        )
        .where(Category.user_id == user.id)
        .group_by(Category.id)
        .order_by(Category.created_at.desc())
    )

    result = await db.execute(statement)

    return [
        (category, Decimal(str(spend)), int(missing_count))
        for category, spend, missing_count in result.all()
    ]
