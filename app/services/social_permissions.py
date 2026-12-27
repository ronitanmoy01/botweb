"""Social permission checks shared by HTTP routes and the SSE stream.

These are the single source of truth for who may view, message, friend and
discover whom. Blocks always take precedence, then account activation, then the
recipient's current ``message_privacy`` setting. HTTP and SSE paths must
both call these — never rely on a hidden button as access control.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.friends import Friendship, UserBlock
from app.models.user import User

PRIVACY_EVERYONE = "everyone"
PRIVACY_FRIENDS_ONLY = "friends_only"
PRIVACY_NOBODY = "nobody"


def privacy_of(user: User) -> str:
    """Return the user's messaging privacy setting, falling back to 'everyone'."""
    value = getattr(user, "message_privacy", None)
    return value if value in (PRIVACY_EVERYONE, PRIVACY_FRIENDS_ONLY, PRIVACY_NOBODY) else PRIVACY_EVERYONE


async def is_blocked(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> bool:
    """True when either user has blocked the other (blocking is mutual in effect)."""
    if a == b:
        return True
    row = await session.scalar(
        select(UserBlock).where(
            UserBlock.blocker_id.in_([a, b]),
            UserBlock.blocked_id.in_([a, b]),
        )
    )
    return row is not None


async def are_friends(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> bool:
    """True when an accepted friendship exists between a and b."""
    low, high = sorted((str(a), str(b)))
    row = await session.scalar(
        select(Friendship).where(Friendship.user_a_id == uuid.UUID(low), Friendship.user_b_id == uuid.UUID(high))
    )
    return row is not None


async def blocked_ids(session: AsyncSession, viewer_id: uuid.UUID, candidates: list[uuid.UUID]) -> set[uuid.UUID]:
    """Which candidates have a block with the viewer (either direction), in ONE query."""
    if not candidates:
        return set()
    rows = await session.execute(
        select(UserBlock.blocker_id, UserBlock.blocked_id).where(
            UserBlock.blocker_id.in_([viewer_id, *candidates]),
            UserBlock.blocked_id.in_([viewer_id, *candidates]),
        )
    )
    return {blocked if blocker == viewer_id else blocker for blocker, blocked in rows.all()}


async def friendship_ids(session: AsyncSession, viewer_id: uuid.UUID, candidates: list[uuid.UUID]) -> set[uuid.UUID]:
    """Which candidates are friends with the viewer, in ONE query."""
    if not candidates:
        return set()
    rows = await session.execute(
        select(Friendship.user_a_id, Friendship.user_b_id).where(
            Friendship.user_a_id.in_([viewer_id, *candidates]),
            Friendship.user_b_id.in_([viewer_id, *candidates]),
        )
    )
    return {b if a == viewer_id else a for a, b in rows.all()}


async def can_view_member(session: AsyncSession, viewer: User | None, target: User) -> bool:
    """Whether `viewer` may see `target` in discovery, profiles and search.

    Inactive accounts are hidden from everyone. A blocked user is never shown to
    the blocker (and vice versa) except in the blocked list itself.
    """
    if not target.is_active:
        return False
    if viewer is None:
        return True
    # You always see yourself: is_blocked() reports self as blocked (it is a
    # "may not interact" check), which hid the viewer's own card from /members/.
    if viewer.id == target.id:
        return True
    if await is_blocked(session, viewer.id, target.id):
        return False
    return True


async def can_message(session: AsyncSession, sender: User, recipient: User) -> bool:
    """Whether `sender` may start a conversation with / message `recipient`.

    Order: block beats everything; recipient must be active; then the recipient's
    current privacy setting. Privacy is read live so a change applies immediately
    and an existing conversation cannot bypass it.
    """
    if sender.id == recipient.id:
        return False
    if not recipient.is_active or not sender.is_active:
        return False
    if await is_blocked(session, sender.id, recipient.id):
        return False
    privacy = privacy_of(recipient)
    if privacy == PRIVACY_NOBODY:
        return False
    if privacy == PRIVACY_FRIENDS_ONLY:
        return await are_friends(session, sender.id, recipient.id)
    return True
