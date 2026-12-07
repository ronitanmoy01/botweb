"""Friendship and friend-request business logic.

All state transitions are transactional and concurrency-safe. Reciprocal
requests (A→B and B→A) resolve to a single friendship rather than two. The
canonical pair helper keeps friendships and conversations consistent.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.friends import FriendRequest, FriendRequestStatus, Friendship, UserBlock, pair_key
from app.models.user import User
from app.services import social_permissions


def _utcnow() -> datetime:
    """Naive UTC datetime matching repo convention (Postgres TIMESTAMP WITHOUT TIME ZONE)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def status_between(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> str:
    """Return 'friends', 'request_sent', 'request_received', 'blocked' or 'none'."""
    if a == b:
        return "none"
    if await social_permissions.is_blocked(session, a, b):
        return "blocked"
    low, high = pair_key(a, b)
    friendship = await session.scalar(
        select(Friendship).where(Friendship.user_a_id == uuid.UUID(low), Friendship.user_b_id == uuid.UUID(high))
    )
    if friendship is not None:
        return "friends"
    pending = await session.scalar(
        select(FriendRequest).where(
            FriendRequest.status == FriendRequestStatus.PENDING,
            or_(
                (FriendRequest.requester_id == a) & (FriendRequest.recipient_id == b),
                (FriendRequest.requester_id == b) & (FriendRequest.recipient_id == a),
            ),
        )
    )
    if pending is not None:
        return "request_sent" if pending.requester_id == a else "request_received"
    return "none"


async def send_request(session: AsyncSession, requester: User, recipient: User) -> tuple[bool, str]:
    """Send a friend request. Returns (ok, message).

    Handles the reciprocal case: if `recipient` already sent `requester` a pending
    request, accepting it here creates the friendship immediately. Returns
    (True, "friendship_created") or (True, "request_sent") on success.
    """
    if requester.id == recipient.id:
        return False, "You cannot send a friend request to yourself."
    if not recipient.is_active:
        return False, "That account is not active."
    if await social_permissions.is_blocked(session, requester.id, recipient.id):
        return False, "You cannot send a friend request to a blocked user."

    # Existing accepted friendship?
    if await social_permissions.are_friends(session, requester.id, recipient.id):
        return False, "You are already friends."

    # Reciprocal pending request from recipient -> requester? Accept it.
    reciprocal = await session.scalar(
        select(FriendRequest).where(
            FriendRequest.status == FriendRequestStatus.PENDING,
            FriendRequest.requester_id == recipient.id,
            FriendRequest.recipient_id == requester.id,
        )
    )
    if reciprocal is not None:
        reciprocal.status = FriendRequestStatus.ACCEPTED
        reciprocal.decided_at = _utcnow()
        await _create_friendship(session, requester.id, recipient.id)
        await session.commit()
        return True, "friendship_created"

    # Existing identical pending request from requester -> recipient?
    existing = await session.scalar(
        select(FriendRequest).where(
            FriendRequest.status == FriendRequestStatus.PENDING,
            FriendRequest.requester_id == requester.id,
            FriendRequest.recipient_id == recipient.id,
        )
    )
    if existing is not None:
        return False, "Friend request already sent."

    # Recreate a previously rejected/canceled request instead of inserting a new pair row.
    prior = await session.scalar(
        select(FriendRequest).where(
            FriendRequest.requester_id == requester.id,
            FriendRequest.recipient_id == recipient.id,
        )
    )
    if prior is not None:
        prior.status = FriendRequestStatus.PENDING
        prior.decided_at = None
    else:
        session.add(FriendRequest(requester_id=requester.id, recipient_id=recipient.id))
    await session.commit()
    return True, "request_sent"


async def _create_friendship(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> Friendship:
    low, high = pair_key(a, b)
    friendship = Friendship(user_a_id=uuid.UUID(low), user_b_id=uuid.UUID(high))
    session.add(friendship)
    await session.flush()
    return friendship


async def accept_request(session: AsyncSession, user: User, request_id: uuid.UUID) -> tuple[bool, str]:
    """Accept an incoming pending request as `user`."""
    request = await session.scalar(
        select(FriendRequest).where(FriendRequest.id == request_id, FriendRequest.recipient_id == user.id)
    )
    if request is None or request.status != FriendRequestStatus.PENDING:
        return False, "Request not found or already handled."
    if await social_permissions.is_blocked(session, user.id, request.requester_id):
        request.status = FriendRequestStatus.REJECTED
        request.decided_at = _utcnow()
        await session.commit()
        return False, "You cannot accept a request from a blocked user."
    request.status = FriendRequestStatus.ACCEPTED
    request.decided_at = _utcnow()
    await _create_friendship(session, user.id, request.requester_id)
    await session.commit()
    return True, "Friend request accepted."


async def reject_request(session: AsyncSession, user: User, request_id: uuid.UUID) -> tuple[bool, str]:
    request = await session.scalar(
        select(FriendRequest).where(FriendRequest.id == request_id, FriendRequest.recipient_id == user.id)
    )
    if request is None or request.status != FriendRequestStatus.PENDING:
        return False, "Request not found or already handled."
    request.status = FriendRequestStatus.REJECTED
    request.decided_at = _utcnow()
    await session.commit()
    return True, "Friend request rejected."


async def cancel_request(session: AsyncSession, user: User, request_id: uuid.UUID) -> tuple[bool, str]:
    request = await session.scalar(
        select(FriendRequest).where(FriendRequest.id == request_id, FriendRequest.requester_id == user.id)
    )
    if request is None or request.status != FriendRequestStatus.PENDING:
        return False, "Request not found or already handled."
    request.status = FriendRequestStatus.CANCELED
    request.decided_at = _utcnow()
    await session.commit()
    return True, "Friend request canceled."


async def remove_friend(session: AsyncSession, user: User, other_id: uuid.UUID) -> tuple[bool, str]:
    low, high = pair_key(user.id, other_id)
    friendship = await session.scalar(
        select(Friendship).where(Friendship.user_a_id == uuid.UUID(low), Friendship.user_b_id == uuid.UUID(high))
    )
    if friendship is None:
        return False, "You are not friends with that member."
    await session.execute(delete(Friendship).where(Friendship.id == friendship.id))
    await session.commit()
    # Conversation history is preserved; friendship removal is independent of messaging.
    return True, "Friend removed."


async def block_user(session: AsyncSession, blocker: User, blocked_id: uuid.UUID) -> tuple[bool, str]:
    if blocker.id == blocked_id:
        return False, "You cannot block yourself."
    target = await session.get(User, blocked_id)
    if target is None:
        return False, "Member not found."
    existing = await session.scalar(
        select(UserBlock).where(UserBlock.blocker_id == blocker.id, UserBlock.blocked_id == blocked_id)
    )
    if existing is not None:
        return False, "Already blocked."
    session.add(UserBlock(blocker_id=blocker.id, blocked_id=blocked_id))
    # Blocking removes any friendship immediately.
    low, high = pair_key(blocker.id, blocked_id)
    await session.execute(delete(Friendship).where(Friendship.user_a_id == uuid.UUID(low), Friendship.user_b_id == uuid.UUID(high)))
    # ...and cancels pending requests in both directions so neither can be accepted later.
    pending = (
        select(FriendRequest).where(
            FriendRequest.status == FriendRequestStatus.PENDING,
            or_(
                (FriendRequest.requester_id == blocker.id) & (FriendRequest.recipient_id == blocked_id),
                (FriendRequest.requester_id == blocked_id) & (FriendRequest.recipient_id == blocker.id),
            ),
        )
    )
    for req in (await session.scalars(pending)).all():
        req.status = FriendRequestStatus.CANCELED
        req.decided_at = _utcnow()
    await session.commit()
    return True, "User blocked."


async def unblock_user(session: AsyncSession, blocker: User, blocked_id: uuid.UUID) -> tuple[bool, str]:
    row = await session.scalar(
        select(UserBlock).where(UserBlock.blocker_id == blocker.id, UserBlock.blocked_id == blocked_id)
    )
    if row is None:
        return False, "Not blocked."
    await session.execute(delete(UserBlock).where(UserBlock.id == row.id))
    await session.commit()
    return True, "User unblocked."
