from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.repositories.category import (
    create_category as repository_create_category,
    get_categories_with_spending,
)
from app.schemas.category import (
    CategoryCreateRequest,
    CategoryResponse,
)


def calculate_budget_percentage(
    spending: Decimal,
    budget: Decimal | None,
) -> Decimal | None:
    if budget is None or budget == 0:
        return None

    return (
        spending / budget * Decimal("100")
    ).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


async def create_user_category(
    db: AsyncSession,
    user: User,
    data: CategoryCreateRequest,
) -> CategoryResponse:
    try:
        category = await repository_create_category(
            db=db,
            user_id=user.id,
            name=data.name,
            monthly_budget=data.monthly_budget,
        )

        await db.commit()
        await db.refresh(category)

    except IntegrityError:
        await db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A category with this name already exists.",
        ) from None

    return CategoryResponse(
        id=category.id,
        name=category.name,
        monthly_budget=category.monthly_budget,
        current_month_spend=Decimal("0.00"),
        budget_used_percent=calculate_budget_percentage(
            Decimal("0.00"),
            category.monthly_budget,
        ),
    )


async def list_user_categories(
    db: AsyncSession,
    user: User,
) -> list[CategoryResponse]:
    rows = await get_categories_with_spending(
        db=db,
        user=user,
    )

    categories = []

    for category, spending, missing_rate_count in rows:
        if missing_rate_count:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Exchange rates are missing for "
                    "one or more expenses in this month."
                ),
            )

        categories.append(
            CategoryResponse(
                id=category.id,
                name=category.name,
                monthly_budget=category.monthly_budget,
                current_month_spend=spending,
                budget_used_percent=calculate_budget_percentage(
                    spending,
                    category.monthly_budget,
                ),
            )
        )

    return categories
