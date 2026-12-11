from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.notification import Notification
from app.repositories.notification import (
    create_notification_if_new,
    list_user_notifications,
    mark_notification_read,
)


BUDGET_NOTIFICATION_TYPES = {
    "budget_80_percent",
    "budget_100_percent",
}


def build_budget_notification(
    *,
    event_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if event_type not in BUDGET_NOTIFICATION_TYPES:
        raise ValueError(f"Unsupported outbox event type: {event_type}")

    required_fields = (
        "user_id",
        "category_id",
        "category_name",
        "year",
        "month",
        "threshold_percent",
        "budget",
        "spending",
    )

    missing_fields = [
        field for field in required_fields if field not in payload
    ]
    if missing_fields:
        raise ValueError(
            f"Budget event is missing fields: {', '.join(missing_fields)}"
        )

    category_name = str(payload["category_name"])
    threshold = payload["threshold_percent"]
    spending = payload["spending"]
    budget = payload["budget"]
    month_name = payload.get("month_name", str(payload["month"]))
    year = payload["year"]

    return {
        "user_id": UUID(str(payload["user_id"])),
        "dedupe_key": (
            f"{event_type}:{payload['category_id']}:"
            f"{year}:{payload['month']}"
        ),
        "notification_type": event_type,
        "title": f"Budget alert: {category_name}",
        "message": (
            f"You have used {threshold}% of your monthly budget for "
            f"{category_name}. Spending: {spending}; budget: {budget} "
            f"({month_name} {year})."
        ),
        "payload": payload,
    }


async def create_budget_notification(
    db: AsyncSession,
    *,
    event_type: str,
    payload: dict[str, Any],
) -> Notification | None:
    notification_data = build_budget_notification(
        event_type=event_type,
        payload=payload,
    )

    return await create_notification_if_new(
        db,
        **notification_data,
    )


async def list_notifications_for_user(
    db: AsyncSession,
    *,
    user_id: UUID,
    limit: int = 50,
    unread_only: bool = False,
) -> tuple[list[Notification], int]:
    notifications = await list_user_notifications(
        db,
        user_id=user_id,
        limit=limit,
        unread_only=unread_only,
    )

    unread_count_statement = select(func.count()).select_from(
        Notification
    ).where(
        Notification.user_id == user_id,
        Notification.read_at.is_(None),
    )

    result = await db.execute(unread_count_statement)
    unread_count = result.scalar_one()

    return notifications, unread_count


async def mark_user_notification_read(
    db: AsyncSession,
    *,
    user_id: UUID,
    notification_id: UUID,
) -> Notification | None:
    notification = await mark_notification_read(
        db,
        user_id=user_id,
        notification_id=notification_id,
    )

    if notification is not None:
        await db.commit()

    return notification
