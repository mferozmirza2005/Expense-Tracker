from decimal import Decimal
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, tuple_, update, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.db.models.expense import Expense


async def get_user_category(
    db: AsyncSession,
    user_id: UUID,
    category_id: UUID,
) -> Category | None:
    statement = select(Category).where(
        Category.id == category_id,
        Category.user_id == user_id,
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def create_expense(
    db: AsyncSession,
    *,
    user_id: UUID,
    category_id: UUID,
    amount: Decimal,
    currency: str,
    spent_on: date,
    description: str | None,
) -> Expense:
    expense = Expense(
        user_id=user_id,
        category_id=category_id,
        amount=amount,
        currency=currency,
        spent_on=spent_on,
        description=description,
    )

    db.add(expense)
    await db.flush()
    await db.refresh(expense)

    return expense


async def get_expense(
    db: AsyncSession,
    user_id: UUID,
    expense_id: UUID,
) -> Expense | None:
    statement = select(Expense).where(
        Expense.id == expense_id,
        Expense.user_id == user_id,
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def get_expense_for_update(
    db: AsyncSession,
    user_id: UUID,
    expense_id: UUID,
) -> Expense | None:
    statement = (
        select(Expense)
        .where(
            Expense.id == expense_id,
            Expense.user_id == user_id,
        )
        .with_for_update()
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def list_expenses(
    db: AsyncSession,
    *,
    user_id: UUID,
    category_id: UUID | None = None,
    currency: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    min_amount: Decimal | None = None,
    max_amount: Decimal | None = None,
    q: str | None = None,
    cursor_spent_on: date | None = None,
    cursor_id: UUID | None = None,
    snapshot_created_at: datetime | None = None,
    limit: int = 50,
) -> tuple[list[Expense], datetime]:
    if snapshot_created_at is None:
        snapshot_result = await db.execute(select(func.now()))
        snapshot_created_at = snapshot_result.scalar_one()

    statement = select(Expense).where(
        Expense.user_id == user_id,
        Expense.created_at <= snapshot_created_at,
    )

    if category_id is not None:
        statement = statement.where(Expense.category_id == category_id)

    if currency is not None:
        statement = statement.where(Expense.currency == currency)

    if date_from is not None:
        statement = statement.where(Expense.spent_on >= date_from)

    if date_to is not None:
        statement = statement.where(Expense.spent_on <= date_to)

    if min_amount is not None:
        statement = statement.where(Expense.amount >= min_amount)

    if max_amount is not None:
        statement = statement.where(Expense.amount <= max_amount)

    if q:
        statement = statement.where(Expense.description.ilike(f"%{q}%"))

    if cursor_spent_on is not None and cursor_id is not None:
        statement = statement.where(
            tuple_(Expense.spent_on, Expense.id)
            < tuple_(cursor_spent_on, cursor_id)
        )

    statement = (
        statement
        .order_by(
            Expense.spent_on.desc(),
            Expense.id.desc(),
        )
        .limit(limit + 1)
    )

    result = await db.execute(statement)

    return list[Expense](result.scalars().all()), snapshot_created_at


async def update_expense_if_version_matches(
    db: AsyncSession,
    *,
    user_id: UUID,
    expense_id: UUID,
    expected_version: int,
    values: Any,
) -> Expense | None:
    statement = (
        update(Expense)
        .where(
            Expense.id == expense_id,
            Expense.user_id == user_id,
            Expense.version == expected_version,
        )
        .values(
            **values,
            version=Expense.version + 1,
            updated_at=func.now(),
        )
        .returning(Expense)
        .execution_options(synchronize_session=False)
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def set_expense_receipt_key(
    db: AsyncSession,
    *,
    user_id: UUID,
    expense_id: UUID,
    receipt_key: str,
) -> Expense | None:
    statement = (
        update(Expense)
        .where(
            Expense.id == expense_id,
            Expense.user_id == user_id,
        )
        .values(
            receipt_key=receipt_key,
            version=Expense.version + 1,
            updated_at=func.now(),
        )
        .returning(Expense)
        .execution_options(synchronize_session=False)
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def delete_expense(
    db: AsyncSession,
    *,
    user_id: UUID,
    expense_id: UUID,
) -> bool:
    statement = (
        delete(Expense)
        .where(
            Expense.id == expense_id,
            Expense.user_id == user_id,
        )
        .returning(Expense.id)
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none() is not None
