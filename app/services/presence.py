"""Presence tracking: who is online right now.

Connection state lives in the in-process ConnectionManager (app/core/websocket.py).
This service records the durable last-seen snapshot and online flag in the DB,
written on transitions only (connect / disconnect), never on every heartbeat, so
the database is not hammered. Querying presence is done through the manager; the
DB row is the fallback for last-seen after a restart.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.friends import UserPresence


def _utcnow() -> datetime:
    """Naive UTC datetime matching repo convention (Postgres TIMESTAMP WITHOUT TIME ZONE)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def set_online(session: AsyncSession, user_id: uuid.UUID, is_online: bool) -> None:
    """Record an online/offline transition and stamp last_seen."""
    presence = await session.scalar(select(UserPresence).where(UserPresence.user_id == user_id))
    now = _utcnow()
    if presence is None:
        presence = UserPresence(user_id=user_id, is_online=is_online, last_seen_at=now)
        session.add(presence)
    else:
        presence.is_online = is_online
        presence.last_seen_at = now
    await session.commit()


async def last_seen(session: AsyncSession, user_id: uuid.UUID) -> datetime | None:
    presence = await session.scalar(select(UserPresence).where(UserPresence.user_id == user_id))
    return presence.last_seen_at if presence else None


async def is_online_in_db(session: AsyncSession, user_id: uuid.UUID) -> bool:
    presence = await session.scalar(select(UserPresence).where(UserPresence.user_id == user_id))
    return bool(presence and presence.is_online)
