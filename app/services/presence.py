"""Presence tracking: who is online right now.

Live connection state lives in the SSE dispatcher (app/core/events.py). This
service records the durable last-seen snapshot and online flag in the DB, written
on transitions only (connect / disconnect), never on every heartbeat, so the
database is not hammered.

``is_online_live`` combines the two so a crashed process cannot leave a user
"online" forever: a live connection wins, otherwise the last heartbeat must be
within ``PRESENCE_GRACE_SECONDS``.
"""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import dispatcher
from app.models.friends import UserPresence

# A user counts as online for this long after their last heartbeat. Covers a
# dropped connection before the browser reconnects.
PRESENCE_GRACE_SECONDS = 90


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


async def touch(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Refresh last_seen from a heartbeat without writing on every call."""
    presence = await session.scalar(select(UserPresence).where(UserPresence.user_id == user_id))
    now = _utcnow()
    if presence is None:
        session.add(UserPresence(user_id=user_id, is_online=True, last_seen_at=now))
        await session.commit()
        return
    # One write per PRESENCE_GRACE_SECONDS/3 keeps the row fresh without hammering.
    if presence.last_seen_at is None or (now - presence.last_seen_at).total_seconds() > PRESENCE_GRACE_SECONDS / 3:
        presence.last_seen_at = now
        presence.is_online = True
        await session.commit()


async def last_seen(session: AsyncSession, user_id: uuid.UUID) -> datetime | None:
    presence = await session.scalar(select(UserPresence).where(UserPresence.user_id == user_id))
    return presence.last_seen_at if presence else None


async def is_online_in_db(session: AsyncSession, user_id: uuid.UUID) -> bool:
    presence = await session.scalar(select(UserPresence).where(UserPresence.user_id == user_id))
    return bool(presence and presence.is_online)


async def is_online_live(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """True when the user has a live SSE connection or a recent heartbeat."""
    if dispatcher.has_connection(user_id):
        return True
    presence = await session.scalar(select(UserPresence).where(UserPresence.user_id == user_id))
    if presence is None or presence.last_seen_at is None:
        return False
    return presence.last_seen_at > _utcnow() - timedelta(seconds=PRESENCE_GRACE_SECONDS)


async def is_online_live_many(session: AsyncSession, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, bool]:
    """Online state for a page of users in ONE query instead of one per row."""
    if not user_ids:
        return {}
    cutoff = _utcnow() - timedelta(seconds=PRESENCE_GRACE_SECONDS)
    rows = (
        await session.scalars(select(UserPresence).where(UserPresence.user_id.in_(user_ids)))
    ).all()
    recent = {row.user_id for row in rows if row.last_seen_at is not None and row.last_seen_at > cutoff}
    return {user_id: dispatcher.has_connection(user_id) or user_id in recent for user_id in user_ids}


async def conversation_partners(session: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Everyone who should see this user's online dot: conversation partners and friends."""
    from app.models.friends import Friendship
    from app.models.messaging import ConversationMember

    conv_ids = select(ConversationMember.conversation_id).where(ConversationMember.user_id == user_id)
    partners = set(
        (
            await session.scalars(
                select(ConversationMember.user_id).where(
                    ConversationMember.conversation_id.in_(conv_ids),
                    ConversationMember.user_id != user_id,
                )
            )
        ).all()
    )
    # Friends see each other's dot on /friends/ and /members/ too.
    friends = set(
        (
            await session.scalars(
                select(Friendship.user_b_id).where(Friendship.user_a_id == user_id)
            )
        ).all()
    ) | set(
        (
            await session.scalars(
                select(Friendship.user_a_id).where(Friendship.user_b_id == user_id)
            )
        ).all()
    )
    return list(partners | friends)


def broadcast_presence(user_id: uuid.UUID, online: bool, partners: list[uuid.UUID]) -> None:
    """Push an ephemeral ``presence.change`` (no row, no ``id:``) to each partner's stream.

    This is what flips the conversation-header dot: the client listens for
    ``presence.change`` but nothing emitted it before, so an online user never
    showed green. The user's own id is included so their own dot on /members/
    and /friends/ turns green without a reload.
    """
    payload = {"type": "presence.change", "data": {"user_id": str(user_id), "online": online}}
    for partner_id in {user_id, *partners}:
        dispatcher.publish(partner_id, payload)
