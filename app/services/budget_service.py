from calendar import month_name
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.category import Category
from app.repositories.budget import get_category_monthly_spend
from app.repositories.outbox import enqueue_event


THRESHOLDS = (
    (Decimal("80"), "budget_80_percent"),
    (Decimal("100"), "budget_100_percent"),
)


async def enqueue_budget_threshold_events(
    db: AsyncSession,
    *,
    category: Category,
    user_id: UUID,
    year: int,
    month: int,
    previous_spend: Decimal,
    current_spend: Decimal,
    missing_rates: int,
) -> int:
    """
    Enqueue events only when spending crosses a budget threshold.

    Must execute inside the same transaction as the expense mutation.
    """

    budget = category.monthly_budget

    if budget is None or budget <= Decimal("0"):
        return 0

    # Avoid misleading alerts if currency conversion is incomplete.
    if missing_rates:
        return 0

    previous_spend = Decimal(str(previous_spend))
    current_spend = Decimal(str(current_spend))

    created = 0

    for threshold, event_type in THRESHOLDS:
        threshold_amount = budget * threshold / Decimal("100")

        crossed_threshold = (
            previous_spend < threshold_amount
            and current_spend >= threshold_amount
        )

        if not crossed_threshold:
            continue

        await enqueue_event(
            db,
            event_type=event_type,
            payload={
                "user_id": str(user_id),
                "category_id": str(category.id),
                "category_name": category.name,
                "year": year,
                "month": month,
                "month_name": month_name[month],
                "budget": str(budget),
                "spending": str(current_spend),
                "threshold_percent": int(threshold),
                "threshold_amount": str(threshold_amount),
            },
        )

        created += 1

    return created


async def evaluate_category_budget(
    db: AsyncSession,
    *,
    category: Category,
    user_id: UUID,
    year: int,
    month: int,
    previous_spend: Decimal,
) -> int:
    """
    Recalculate monthly spending after an expense mutation
    and enqueue newly crossed budget thresholds.
    """

    current_spend, missing_rates = await get_category_monthly_spend(
        db,
        user_id=user_id,
        category_id=category.id,
        year=year,
        month=month,
    )

    return await enqueue_budget_threshold_events(
        db,
        category=category,
        user_id=user_id,
        year=year,
        month=month,
        previous_spend=previous_spend,
        current_spend=current_spend,
        missing_rates=missing_rates,
    )
