import logging
from decimal import Decimal
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.db.models.expense import Expense
from app.db.models.user import User
from app.repositories.budget import (
    get_category_monthly_spend,
    lock_user_category,
)
from app.core.constants import (
    RECEIPT_CONTENT_TYPES,
    RECEIPT_MAX_BYTES,
    RECEIPT_URL_EXPIRE_SECONDS,
)
from app.repositories.expense import (
    create_expense,
    delete_expense,
    get_expense,
    get_expense_for_update,
    list_expenses,
    set_expense_receipt_key,
    update_expense_if_version_matches,
)
from app.repositories.receipt_cleanup import (
    enqueue_receipt_cleanup,
    mark_cleanup_completed_by_key,
)
from app.services.object_storage import (
    create_presigned_download,
    create_presigned_upload,
    delete_file,
    detect_receipt_type,
    head_object,
    read_object_prefix,
)
from app.schemas.expense import (
    ExpenseCreateRequest,
    ExpenseResponse,
    ExpenseUpdateRequest,
)
from app.services.budget_service import evaluate_category_budget
from app.services.idempotency_service import (
    IDEMPOTENCY_TTL,
    acquire_idempotency_lock,
    delete_expired_idempotency_record,
    generate_request_hash,
    get_idempotency_record,
    is_idempotency_record_active,
    save_idempotency_record,
    utc_now,
)
from app.utils.pagination import (
    build_filter_hash,
    decode_cursor,
    encode_cursor,
)


logger = logging.getLogger(__name__)


def _expense_not_found() -> AppException:
    return AppException(
        message="Expense not found.",
        code="EXPENSE_NOT_FOUND",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def _category_not_found() -> AppException:
    return AppException(
        message="Category not found.",
        code="CATEGORY_NOT_FOUND",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def _validate_idempotency_replay(
    record: Any,
    request_hash: str,
) -> dict[str, Any]:
    if record.request_hash != request_hash:
        raise AppException(
            message="This idempotency key was already used with a different request.",
            code="IDEMPOTENCY_KEY_REUSED",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    return record.response_body


async def create_expense_with_budget(
    db: AsyncSession,
    *,
    user_id: UUID,
    data: ExpenseCreateRequest,
) -> Expense:
    """
    Create an expense and enqueue budget events without committing.

    The caller owns the transaction. This function must never commit
    or roll back the caller's transaction.
    """
    category = await lock_user_category(
        db,
        user_id=user_id,
        category_id=data.category_id,
    )

    if category is None:
        raise _category_not_found()

    previous_spend, _ = await get_category_monthly_spend(
        db,
        user_id=user_id,
        category_id=category.id,
        year=data.spent_on.year,
        month=data.spent_on.month,
    )

    expense = await create_expense(
        db,
        user_id=user_id,
        category_id=data.category_id,
        amount=data.amount,
        currency=data.currency,
        spent_on=data.spent_on,
        description=data.description,
    )

    await db.flush()

    await evaluate_category_budget(
        db,
        category=category,
        user_id=user_id,
        year=data.spent_on.year,
        month=data.spent_on.month,
        previous_spend=previous_spend,
    )

    return expense


async def create_user_expense(
    db: AsyncSession,
    *,
    user: User,
    data: ExpenseCreateRequest,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    # Capture scalar user_id before any rollback() expires ORM attributes on `user`.
    user_id = user.id
    request_payload = data.model_dump(mode="json")
    request_hash = generate_request_hash(request_payload)

    try:
        if idempotency_key is not None:
            # Serialize concurrent requests for the same (user_id, idempotency_key)
            # within the active PostgreSQL transaction.
            await acquire_idempotency_lock(
                db,
                user_id=user_id,
                idempotency_key=idempotency_key,
            )

            now = utc_now()
            existing_record = await get_idempotency_record(
                db,
                user_id=user_id,
                idempotency_key=idempotency_key,
            )

            if existing_record is not None and is_idempotency_record_active(
                existing_record,
                now,
            ):
                response_body = _validate_idempotency_replay(
                    existing_record,
                    request_hash,
                )
                await db.rollback()
                return response_body

            if existing_record is not None:
                # The record has expired. Delete it while still holding the
                # transaction-scoped advisory lock so the unique key can be reused.
                await delete_expired_idempotency_record(
                    db,
                    user_id=user_id,
                    idempotency_key=idempotency_key,
                    now=now,
                )
        else:
            now = utc_now()
            existing_record = None

        expense = await create_expense_with_budget(
            db,
            user_id=user_id,
            data=data,
        )

        response_body = ExpenseResponse.model_validate(
            expense
        ).model_dump(mode="json")

        if idempotency_key is not None:
            await save_idempotency_record(
                db,
                user_id=user_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response_status=status.HTTP_201_CREATED,
                response_body=response_body,
                created_at=now,
                expires_at=now + IDEMPOTENCY_TTL,
            )

        await db.commit()

        return response_body

    except IntegrityError:
        await db.rollback()

        # Defense-in-depth fallback if unique constraint is hit outside lock scope.
        if idempotency_key is not None:
            recovery_now = utc_now()
            existing_record = await get_idempotency_record(
                db,
                user_id=user_id,
                idempotency_key=idempotency_key,
            )

            if existing_record is not None and is_idempotency_record_active(
                existing_record,
                recovery_now,
            ):
                return _validate_idempotency_replay(
                    existing_record,
                    request_hash,
                )

        raise
    except Exception:
        await db.rollback()
        raise


async def get_user_expense(
    db: AsyncSession,
    *,
    user: User,
    expense_id: UUID,
) -> Expense:
    expense = await get_expense(
        db,
        user.id,
        expense_id,
    )

    if expense is None:
        raise _expense_not_found()

    return expense


async def list_user_expenses(
    db: AsyncSession,
    *,
    user: User,
    category_id: UUID | None = None,
    currency: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    min_amount: Decimal | None = None,
    max_amount: Decimal | None = None,
    q: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    if date_from is not None and date_to is not None and date_from > date_to:
        raise AppException(
            message="date_from cannot be later than date_to.",
            code="INVALID_DATE_RANGE",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    if min_amount is not None and max_amount is not None:
        if min_amount > max_amount:
            raise AppException(
                message="min_amount cannot be greater than max_amount.",
                code="INVALID_AMOUNT_RANGE",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )

    if not 1 <= limit <= 100:
        raise AppException(
            message="Limit must be between 1 and 100.",
            code="INVALID_LIMIT",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    currency = currency.strip().upper() if currency else None
    q = q.strip() if q and q.strip() else None

    filters = {
        "category_id": category_id,
        "currency": currency,
        "date_from": date_from,
        "date_to": date_to,
        "min_amount": min_amount,
        "max_amount": max_amount,
        "q": q,
    }
    filter_hash = build_filter_hash(filters)

    cursor_data = (
        decode_cursor(cursor, expected_filter_hash=filter_hash)
        if cursor
        else None
    )

    expenses, snapshot_created_at = await list_expenses(
        db,
        user_id=user.id,
        category_id=category_id,
        currency=currency,
        date_from=date_from,
        date_to=date_to,
        min_amount=min_amount,
        max_amount=max_amount,
        q=q,
        cursor_spent_on=cursor_data["spent_on"] if cursor_data else None,
        cursor_id=cursor_data["id"] if cursor_data else None,
        snapshot_created_at=(
            cursor_data["snapshot_created_at"] if cursor_data else None
        ),
        limit=limit,
    )

    has_more = len(expenses) > limit
    items = expenses[:limit]
    next_cursor = None

    if has_more and items:
        last_item = items[-1]
        next_cursor = encode_cursor(
            spent_on=last_item.spent_on,
            expense_id=last_item.id,
            snapshot_created_at=snapshot_created_at,
            filter_hash=filter_hash,
        )

    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }



async def update_user_expense(
    db: AsyncSession,
    *,
    user: User,
    expense_id: UUID,
    expected_version: int,
    data: ExpenseUpdateRequest,
) -> Expense:
    supplied_fields = data.model_fields_set

    if not supplied_fields:
        raise AppException(
            message="At least one field must be provided for an update.",
            code="EMPTY_UPDATE",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    values: dict[str, Any] = {
        field: getattr(data, field)
        for field in supplied_fields
    }

    required_fields = {
        "category_id",
        "amount",
        "currency",
        "spent_on",
    }

    for field in required_fields.intersection(supplied_fields):
        if values[field] is None:
            raise AppException(
                message=f"{field} cannot be null.",
                code="INVALID_NULL_VALUE",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )

    try:
        # Lock the expense first so its original budget period cannot
        # change while we calculate the before/after spending totals.
        existing_expense = await get_expense_for_update(
            db,
            user.id,
            expense_id,
        )

        if existing_expense is None:
            raise _expense_not_found()

        # Preserve the original budget period.
        old_category_id = existing_expense.category_id
        old_spent_on = existing_expense.spent_on

        # Resolve the destination budget period.
        new_category_id = values.get("category_id", old_category_id)
        new_spent_on = values.get("spent_on", old_spent_on)

        # Lock both affected categories in a deterministic order.
        # This reduces deadlock risk when concurrent updates move
        # expenses between categories.
        affected_category_ids = sorted(
            {old_category_id, new_category_id},
            key=str,
        )

        locked_categories = {}

        for category_id in affected_category_ids:
            category = await lock_user_category(
                db,
                user_id=user.id,
                category_id=category_id,
            )

            if category is None:
                raise _category_not_found()

            locked_categories[category_id] = category

        new_category = locked_categories[new_category_id]

        # Identify the unique budget periods affected by this update.
        affected_periods = {
            (
                old_category_id,
                old_spent_on.year,
                old_spent_on.month,
            ),
            (
                new_category_id,
                new_spent_on.year,
                new_spent_on.month,
            ),
        }

        # Capture spending before applying the update.
        previous_spending = {}

        for category_id, year, month in sorted(
            affected_periods,
            key=lambda item: (str(item[0]), item[1], item[2]),
        ):
            previous_spending[(category_id, year, month)] = (
                await get_category_monthly_spend(
                    db,
                    user_id=user.id,
                    category_id=category_id,
                    year=year,
                    month=month,
                )
            )[0]

        # Keep the optimistic version check as defense in depth.
        updated_expense = await update_expense_if_version_matches(
            db,
            user_id=user.id,
            expense_id=expense_id,
            expected_version=expected_version,
            values=values,
        )

        if updated_expense is None:
            raise AppException(
                message=(
                    "The expense has been modified. "
                    "Retrieve its latest version before updating."
                ),
                code="STALE_EXPENSE_VERSION",
                status_code=status.HTTP_412_PRECONDITION_FAILED,
            )

        await db.flush()

        # Recalculate each affected period and enqueue any newly
        # crossed thresholds in the same transaction.
        for category_id, year, month in sorted(
            affected_periods,
            key=lambda item: (str(item[0]), item[1], item[2]),
        ):
            await evaluate_category_budget(
                db,
                category=locked_categories[category_id],
                user_id=user.id,
                year=year,
                month=month,
                previous_spend=previous_spending[
                    (category_id, year, month)
                ],
            )

        await db.commit()
        await db.refresh(updated_expense)

        return updated_expense

    except Exception:
        await db.rollback()
        raise



async def delete_user_expense(
    db: AsyncSession,
    *,
    user: User,
    expense_id: UUID,
) -> None:
    try:
        # Lock and capture the expense before deletion.
        expense = await get_expense_for_update(
            db,
            user.id,
            expense_id,
        )

        if expense is None:
            raise _expense_not_found()

        category_id = expense.category_id
        spent_on = expense.spent_on
        receipt_key = expense.receipt_key

        # Lock the affected category until the transaction completes.
        category = await lock_user_category(
            db,
            user_id=user.id,
            category_id=category_id,
        )

        if category is None:
            raise _category_not_found()

        # Capture spending before deleting the expense.
        previous_spend, _ = await get_category_monthly_spend(
            db,
            user_id=user.id,
            category_id=category_id,
            year=spent_on.year,
            month=spent_on.month,
        )

        deleted = await delete_expense(
            db,
            user_id=user.id,
            expense_id=expense_id,
        )

        if not deleted:
            raise _expense_not_found()

        await db.flush()

        # Recalculate the affected budget period after deletion.
        await evaluate_category_budget(
            db,
            category=category,
            user_id=user.id,
            year=spent_on.year,
            month=spent_on.month,
            previous_spend=previous_spend,
        )

        if receipt_key:
            await enqueue_receipt_cleanup(
                db,
                user_id=user.id,
                object_key=receipt_key,
            )

        await db.commit()

        if receipt_key:
            await _delete_receipt_now(db, receipt_key)

    except Exception:
        await db.rollback()
        raise


def _receipt_prefix(user_id: UUID, expense_id: UUID) -> str:
    return f"receipts/{user_id}/{expense_id}/"


def _validate_receipt_key(user_id: UUID, expense_id: UUID, receipt_key: str) -> None:
    prefix = _receipt_prefix(user_id, expense_id)
    if (
        not receipt_key.startswith(prefix)
        or ".." in receipt_key
        or receipt_key != receipt_key.strip()
    ):
        raise AppException(
            message="Receipt key does not belong to this expense.",
            code="INVALID_RECEIPT_KEY",
            status_code=422,
        )


async def _discard_unverified_object(
    db: AsyncSession,
    *,
    user_id: UUID,
    object_key: str,
) -> None:
    try:
        await delete_file(key=object_key)
    except Exception:
        logger.exception("Could not delete rejected receipt %s", object_key)
        await enqueue_receipt_cleanup(
            db,
            user_id=user_id,
            object_key=object_key,
        )
        await db.commit()


async def _delete_receipt_now(db: AsyncSession, object_key: str) -> None:
    try:
        await delete_file(key=object_key)
    except Exception:
        logger.exception(
            "S3 delete failed for %s; cleanup task remains pending.",
            object_key,
        )
        return

    await mark_cleanup_completed_by_key(db, object_key=object_key)
    await db.commit()


async def create_receipt_upload(
    db: AsyncSession,
    *,
    user: User,
    expense_id: UUID,
    content_type: str,
) -> dict[str, Any]:
    expense = await get_expense(db, user.id, expense_id)
    if expense is None:
        raise _expense_not_found()

    extension = RECEIPT_CONTENT_TYPES.get(content_type.strip().lower())
    if extension is None:
        raise AppException(
            message="Receipts must be JPG, PNG, or PDF.",
            code="INVALID_RECEIPT_TYPE",
            status_code=422,
        )

    receipt_key = f"{_receipt_prefix(user.id, expense.id)}{uuid4()}.{extension}"
    presigned = await create_presigned_upload(
        key=receipt_key,
        content_type=content_type.strip().lower(),
    )

    return {
        "upload_url": presigned["upload_url"],
        "fields": presigned["fields"],
        "receipt_key": receipt_key,
        "expires_in": RECEIPT_URL_EXPIRE_SECONDS,
        "max_bytes": RECEIPT_MAX_BYTES,
    }


async def confirm_user_receipt(
    db: AsyncSession,
    *,
    user: User,
    expense_id: UUID,
    receipt_key: str,
) -> Expense:
    expense = await get_expense(db, user.id, expense_id)
    if expense is None:
        raise _expense_not_found()

    _validate_receipt_key(user.id, expense.id, receipt_key)

    metadata = await head_object(key=receipt_key)
    if metadata is None:
        raise AppException(
            message="Uploaded receipt was not found.",
            code="RECEIPT_NOT_FOUND",
            status_code=404,
        )

    size = metadata["content_length"]
    if size < 1 or size > RECEIPT_MAX_BYTES:
        await _discard_unverified_object(
            db,
            user_id=user.id,
            object_key=receipt_key,
        )
        raise AppException(
            message="Receipt must be between 1 byte and 5 MB.",
            code="INVALID_RECEIPT_SIZE",
            status_code=422,
        )

    header = await read_object_prefix(key=receipt_key, length=32)
    detected = detect_receipt_type(header)
    extension = receipt_key.rsplit(".", 1)[-1].lower()

    if detected is None or extension != detected:
        await _discard_unverified_object(
            db,
            user_id=user.id,
            object_key=receipt_key,
        )
        raise AppException(
            message="Receipt contents do not match an allowed JPG, PNG, or PDF file.",
            code="INVALID_RECEIPT_SIGNATURE",
            status_code=422,
        )

    previous_key = expense.receipt_key
    updated = await set_expense_receipt_key(
        db,
        user_id=user.id,
        expense_id=expense.id,
        receipt_key=receipt_key,
    )
    if updated is None:
        raise _expense_not_found()

    if previous_key and previous_key != receipt_key:
        await enqueue_receipt_cleanup(
            db,
            user_id=user.id,
            object_key=previous_key,
        )

    await db.commit()
    return updated


async def get_receipt_download(
    db: AsyncSession,
    *,
    user: User,
    expense_id: UUID,
) -> dict[str, Any]:
    expense = await get_expense(db, user.id, expense_id)
    if expense is None or not expense.receipt_key:
        raise _expense_not_found()

    download_url = await create_presigned_download(key=expense.receipt_key)
    return {
        "download_url": download_url,
        "expires_in": RECEIPT_URL_EXPIRE_SECONDS,
        "receipt_key": expense.receipt_key,
    }
