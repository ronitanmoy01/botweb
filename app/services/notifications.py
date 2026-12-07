"""In-app social notifications: creation, listing and read state."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.messaging import Notification, NotificationType


async def create_notification(
    session: AsyncSession, recipient_id: uuid.UUID, type: str, actor_id: uuid.UUID | None = None, payload: str = "{}"
) -> Notification:
    notification = Notification(recipient_id=recipient_id, type=type, actor_id=actor_id, payload=payload)
    session.add(notification)
    await session.flush()
    return notification


async def unread_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count(Notification.id)).where(
                Notification.recipient_id == user_id, Notification.is_read.is_(False)
            )
        )
        or 0
    )


async def list_notifications(session: AsyncSession, user_id: uuid.UUID, limit: int = 50) -> list[Notification]:
    return list(
        (
            await session.scalars(
                select(Notification)
                .where(Notification.recipient_id == user_id)
                .order_by(Notification.created_at.desc())
                .limit(limit)
            )
        ).all()
    )


async def mark_read(session: AsyncSession, user_id: uuid.UUID, notification_id: uuid.UUID) -> bool:
    result = await session.execute(
        update(Notification)
        .where(Notification.id == notification_id, Notification.recipient_id == user_id)
        .values(is_read=True)
    )
    await session.commit()
    return result.rowcount > 0


async def mark_all_read(session: AsyncSession, user_id: uuid.UUID) -> int:
    result = await session.execute(
        update(Notification).where(Notification.recipient_id == user_id, Notification.is_read.is_(False)).values(is_read=True)
    )
    await session.commit()
    return result.rowcount or 0


async def mark_conversation_notifications_read(
    session: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> int:
    """Clear unread new_message notifications for one conversation.

    Called when the user opens or reads a conversation, so the header bell badge
    does not keep showing messages the user has already seen.
    """
    result = await session.execute(
        update(Notification)
        .where(
            Notification.recipient_id == user_id,
            Notification.type == NotificationType.NEW_MESSAGE,
            Notification.is_read.is_(False),
            Notification.payload.contains(str(conversation_id)),
        )
        .values(is_read=True)
    )
    await session.commit()
    return result.rowcount or 0
