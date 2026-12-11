from typing import Annotated
from decimal import Decimal
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from pydantic import AfterValidator
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User
from app.db.session import get_db
from app.dependencies import get_current_user
from app.core.exceptions import AppException
from app.schemas.expense import (
    ExpenseCreateRequest,
    ExpenseResponse,
    ExpenseUpdateRequest,
    ExpenseListResponse,
)
from app.services.expense_service import (
    create_user_expense,
    delete_user_expense,
    get_user_expense,
    list_user_expenses,
    update_user_expense,
)


router = APIRouter(
    prefix="/expenses",
    tags=["Expenses"],
)


def _parse_if_match(value: str | None) -> int:
    if value is None:
        raise AppException(
            message="If-Match header is required.",
            code="PRECONDITION_REQUIRED",
            status_code=428,
        )

    # Accept standard quoted ETags, for example: "3".
    version_value = value.strip()

    if version_value.startswith("W/"):
        raise AppException(
            message="Weak ETags are not supported.",
            code="INVALID_ETAG",
            status_code=400,
        )

    if version_value.startswith('"') and version_value.endswith('"'):
        version_value = version_value[1:-1]

    try:
        version = int(version_value)
    except ValueError:
        raise AppException(
            message="If-Match must contain a valid expense version.",
            code="INVALID_ETAG",
            status_code=400,
        )

    if version < 1:
        raise AppException(
            message="Expense version must be greater than zero.",
            code="INVALID_ETAG",
            status_code=400,
        )

    return version


def _validate_idempotency_key(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("Idempotency-Key header cannot be empty or whitespace-only.")
    return value


@router.post(
    "",
    response_model=ExpenseResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_expense_endpoint(
    data: ExpenseCreateRequest,
    response: Response,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=255,
        ),
        AfterValidator(_validate_idempotency_key),
    ] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await create_user_expense(
        db,
        user=current_user,
        data=data,
        idempotency_key=idempotency_key,
    )

    response.headers["ETag"] = f'"{result["version"]}"'

    return result


@router.get(
    "",
    response_model=ExpenseListResponse,
    status_code=status.HTTP_200_OK,
)
async def get_expenses_endpoint(
    category_id: UUID | None = None,
    currency: str | None = Query(
        default=None,
        min_length=3,
        max_length=3,
        pattern=r"^[A-Za-z]{3}$",
    ),
    date_from: date | None = None,
    date_to: date | None = None,
    min_amount: Decimal | None = Query(default=None, gt=0),
    max_amount: Decimal | None = Query(default=None, gt=0),
    q: str | None = Query(default=None, max_length=1000),
    cursor: str | None = Query(default=None, min_length=1, max_length=2048),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await list_user_expenses(
        db,
        user=current_user,
        category_id=category_id,
        currency=currency,
        date_from=date_from,
        date_to=date_to,
        min_amount=min_amount,
        max_amount=max_amount,
        q=q,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/{expense_id}",
    response_model=ExpenseResponse,
    status_code=status.HTTP_200_OK,
)
async def get_expense_endpoint(
    expense_id: UUID,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    expense = await get_user_expense(
        db,
        user=current_user,
        expense_id=expense_id,
    )

    response.headers["ETag"] = f'"{expense.version}"'

    return expense


@router.patch(
    "/{expense_id}",
    response_model=ExpenseResponse,
    status_code=status.HTTP_200_OK,
)
async def update_expense_endpoint(
    expense_id: UUID,
    data: ExpenseUpdateRequest,
    response: Response,
    if_match: str | None = Header(
        default=None,
        alias="If-Match",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    expected_version = _parse_if_match(if_match)

    expense = await update_user_expense(
        db,
        user=current_user,
        expense_id=expense_id,
        expected_version=expected_version,
        data=data,
    )

    response.headers["ETag"] = f'"{expense.version}"'

    return expense


@router.delete(
    "/{expense_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_expense_endpoint(
    expense_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await delete_user_expense(
        db,
        user=current_user,
        expense_id=expense_id,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
