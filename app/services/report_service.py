from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.report import get_monthly_report_data
from app.schemas.report import (
    MonthlyCategoryReport,
    MonthlyReportResponse,
)


ZERO = Decimal("0.00")
HUNDRED = Decimal("100")


def _decimal(value: Decimal | int | float | None) -> Decimal:
    if value is None:
        return ZERO
    return Decimal(str(value)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def _percentage(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    if denominator == ZERO:
        return None
    return (numerator / denominator * HUNDRED).quantize(Decimal("0.01"))


async def get_monthly_report(
    db: AsyncSession,
    *,
    user_id: UUID,
    year: int,
    month: int,
) -> MonthlyReportResponse:
    rows = await get_monthly_report_data(
        db,
        user_id=user_id,
        year=year,
        month=month,
    )

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No categories found for this user.",
        )

    current_missing = sum(int(row["current_missing_rates"] or 0) for row in rows)
    previous_missing = sum(int(row["previous_missing_rates"] or 0) for row in rows)

    if current_missing or previous_missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": "Monthly report cannot be calculated because exchange rates are missing.",
                "current_month_missing_rates": current_missing,
                "previous_month_missing_rates": previous_missing,
            },
        )

    base_currency = rows[0]["base_currency"]

    categories: list[MonthlyCategoryReport] = []
    total_current = ZERO
    total_previous = ZERO

    for row in rows:
        current_spend = _decimal(row["current_month_spend"])
        previous_spend = _decimal(row["previous_month_spend"])
        budget = (
            _decimal(row["monthly_budget"])
            if row["monthly_budget"] is not None
            else None
        )

        total_current += current_spend
        total_previous += previous_spend

        categories.append(
            MonthlyCategoryReport(
                category_id=row["category_id"],
                category_name=row["category_name"],
                monthly_budget=budget,
                current_month_spend=current_spend,
                previous_month_spend=previous_spend,
                budget_used_percent=(
                    _percentage(current_spend, budget)
                    if budget is not None and budget > ZERO
                    else None
                ),
                change_amount=current_spend - previous_spend,
            )
        )

    change_amount = total_current - total_previous

    return MonthlyReportResponse(
        year=year,
        month=month,
        base_currency=base_currency,
        total_spend=total_current,
        previous_month_total_spend=total_previous,
        change_amount=change_amount,
        change_percent=_percentage(change_amount, total_previous),
        categories=categories,
    )
