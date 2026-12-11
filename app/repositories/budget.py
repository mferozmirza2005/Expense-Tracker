from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.exchange_rate import ExchangeRate
from app.db.models.expense import Expense
from app.db.models.user import User


async def lock_user_category(
    db: AsyncSession,
    *,
    user_id: UUID,
    category_id: UUID,
) -> Category | None:
    statement = (
        select(Category)
        .where(
            Category.id == category_id,
            Category.user_id == user_id,
        )
        .with_for_update()
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def get_category_monthly_spend(
    db: AsyncSession,
    *,
    user_id: UUID,
    category_id: UUID,
    year: int,
    month: int,
) -> tuple[Decimal, int]:
    month_start = date(year, month, 1)

    if month == 12:
        next_month_start = date(year + 1, 1, 1)
    else:
        next_month_start = date(year, month + 1, 1)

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
        (Expense.currency == User.base_currency, Expense.amount),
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

    statement = (
        select(
            func.coalesce(
                func.sum(converted_amount),
                Decimal("0.00"),
            ).label("total_spend"),
            func.coalesce(
                func.sum(missing_rate),
                0,
            ).label("missing_rates"),
        )
        .select_from(Expense)
        .join(User, User.id == Expense.user_id)
        .where(
            Expense.user_id == user_id,
            Expense.category_id == category_id,
            Expense.spent_on >= month_start,
            Expense.spent_on < next_month_start,
        )
    )

    result = await db.execute(statement)
    row = result.one()

    return Decimal(str(row.total_spend)), int(row.missing_rates)