from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import (
    Numeric,
    and_,
    case,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.exchange_rate import ExchangeRate
from app.db.models.expense import Expense
from app.db.models.user import User


async def get_monthly_report_data(
    db: AsyncSession,
    *,
    user_id,
    year: int,
    month: int,
) -> list[dict]:
    """Fetch current and previous month spending per category in one query."""

    current_start = date(year, month, 1)

    if month == 12:
        next_month_start = date(year + 1, 1, 1)
    else:
        next_month_start = date(year, month + 1, 1)

    previous_start = current_start - timedelta(days=1)
    previous_start = previous_start.replace(day=1)

    # Latest exchange rate for the expense's currency,
    # effective on or before the expense date.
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

    # Latest exchange rate for the user's base currency,
    # effective on or before the expense date.
    base_rate = (
        select(ExchangeRate.rate_to_usd)
        .where(
            ExchangeRate.currency == User.base_currency,
            ExchangeRate.valid_on <= Expense.spent_on,
        )
        .order_by(ExchangeRate.valid_on.desc())
        .limit(1)
        .correlate(Expense, User)
        .scalar_subquery()
    )

    converted_amount = case(
        (
            Expense.currency == User.base_currency,
            Expense.amount,
        ),
        (
            and_(
                expense_rate.is_not(None),
                base_rate.is_not(None),
            ),
            Expense.amount * expense_rate / base_rate,
        ),
        else_=None,
    )

    missing_rate = case(
        (
            and_(
                Expense.currency != User.base_currency,
                or_(
                    expense_rate.is_(None),
                    base_rate.is_(None),
                ),
            ),
            1,
        ),
        else_=0,
    )

    zero_amount = literal(
        Decimal("0.00"),
        type_=Numeric(18, 2),
    )

    current_spend = func.coalesce(
        func.sum(
            case(
                (Expense.spent_on >= current_start, converted_amount),
                else_=None,
            )
        ),
        zero_amount,
    ).label("current_month_spend")

    previous_spend = func.coalesce(
        func.sum(
            case(
                (Expense.spent_on < current_start, converted_amount),
                else_=None,
            )
        ),
        zero_amount,
    ).label("previous_month_spend")

    current_missing_rates = func.coalesce(
        func.sum(
            case(
                (Expense.spent_on >= current_start, missing_rate),
                else_=0,
            )
        ),
        0,
    ).label("current_missing_rates")

    previous_missing_rates = func.coalesce(
        func.sum(
            case(
                (Expense.spent_on < current_start, missing_rate),
                else_=0,
            )
        ),
        0,
    ).label("previous_missing_rates")

    statement = (
        select(
            Category.id.label("category_id"),
            Category.name.label("category_name"),
            Category.monthly_budget.label("monthly_budget"),
            User.base_currency.label("base_currency"),
            current_spend,
            previous_spend,
            current_missing_rates,
            previous_missing_rates,
        )
        .join(User, User.id == Category.user_id)
        .outerjoin(
            Expense,
            and_(
                Expense.category_id == Category.id,
                Expense.user_id == user_id,
                Expense.spent_on >= previous_start,
                Expense.spent_on < next_month_start,
            ),
        )
        .where(Category.user_id == user_id)
        .group_by(
            Category.id,
            Category.name,
            Category.monthly_budget,
            User.base_currency,
        )
        .order_by(Category.name.asc(), Category.id.asc())
    )

    result = await db.execute(statement)

    return [dict(row) for row in result.mappings().all()]
