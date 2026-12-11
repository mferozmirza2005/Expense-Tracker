from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.notification import Notification


async def create_notification_if_new(
    db: AsyncSession,
    *,
    user_id: UUID,
    dedupe_key: str,
    notification_type: str,
    title: str,
    message: str,
    payload: dict[str, Any] | None = None,
) -> Notification | None:
    statement = (
        insert(Notification)
        .values(
            user_id=user_id,
            dedupe_key=dedupe_key,
            notification_type=notification_type,
            title=title,
            message=message,
            payload=payload or {},
        )
        .on_conflict_do_nothing(
            index_elements=[
                Notification.user_id,
                Notification.dedupe_key,
            ]
        )
        .returning(Notification)
    )

    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def list_user_notifications(
    db: AsyncSession,
    *,
    user_id: UUID,
    limit: int = 50,
    unread_only: bool = False,
) -> list[Notification]:
    statement = select(Notification).where(
        Notification.user_id == user_id,
    )

    if unread_only:
        statement = statement.where(Notification.read_at.is_(None))

    statement = (
        statement
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit)
    )

    result = await db.execute(statement)
    return list(result.scalars().all())


async def mark_notification_read(
    db: AsyncSession,
    *,
    user_id: UUID,
    notification_id: UUID,
) -> Notification | None:
    statement = select(Notification).where(
        Notification.id == notification_id,
        Notification.user_id == user_id,
    )

    result = await db.execute(statement)
    notification = result.scalar_one_or_none()

    if notification is not None and notification.read_at is None:
        from datetime import datetime, timezone

        notification.read_at = datetime.now(timezone.utc)
        await db.flush()

    return notification