"""Messaging business logic: conversations, messages, read receipts, mute, search.

A direct conversation is identified by its canonical participant pair, so both
users initiating at once converge on one row. Sending a message persists it to
the database *before* any real-time broadcast; the client request id makes a
retried send idempotent. Read receipts use a per-participant cursor rather than
one row per read operation.
"""

import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.friends import pair_key
from app.models.messaging import Conversation, ConversationMember, Message, MessageDeletion, Notification, NotificationType
from app.models.user import User
from app.services import social_permissions

MAX_MESSAGE_LENGTH = 4000
HISTORY_PAGE_SIZE = 30


def _now() -> datetime:
    """Naive UTC datetime matching repo convention (Postgres TIMESTAMP WITHOUT TIME ZONE)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def get_or_create_conversation(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> tuple[Conversation | None, bool]:
    """Return (conversation, created). None when a == b."""
    if a == b:
        return None, False
    low, high = pair_key(a, b)
    conversation = await session.scalar(
        select(Conversation).where(Conversation.user_a_id == uuid.UUID(low), Conversation.user_b_id == uuid.UUID(high))
    )
    if conversation is not None:
        return conversation, False
    conversation = Conversation(user_a_id=uuid.UUID(low), user_b_id=uuid.UUID(high))
    session.add(conversation)
    await session.flush()
    session.add_all(
        [
            ConversationMember(conversation_id=conversation.id, user_id=uuid.UUID(low)),
            ConversationMember(conversation_id=conversation.id, user_id=uuid.UUID(high)),
        ]
    )
    await session.commit()
    return conversation, True


async def member_of(session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID) -> ConversationMember | None:
    return await session.scalar(
        select(ConversationMember).where(
            ConversationMember.conversation_id == conversation_id, ConversationMember.user_id == user_id
        )
    )


async def conversation_for_user(session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID) -> Conversation | None:
    member = await member_of(session, conversation_id, user_id)
    if member is None:
        return None
    return await session.scalar(select(Conversation).where(Conversation.id == conversation_id))


async def other_participant(session: AsyncSession, conversation: Conversation, user_id: uuid.UUID) -> User | None:
    other_id = conversation.user_b_id if conversation.user_a_id == user_id else conversation.user_a_id
    return await session.get(User, other_id)


async def send_message(
    session: AsyncSession,
    sender: User,
    conversation_id: uuid.UUID,
    content: str,
    client_msg_id: str | None = None,
) -> tuple[Message | None, str]:
    """Persist a message. Returns (message, error). Validates membership, block and privacy."""
    conversation = await conversation_for_user(session, conversation_id, sender.id)
    if conversation is None:
        return None, "You are not a participant in this conversation."
    recipient = await other_participant(session, conversation, sender.id)
    if recipient is None or not recipient.is_active:
        return None, "The recipient account is not active."
    if not await social_permissions.can_message(session, sender, recipient):
        return None, "You cannot send messages to this user right now."
    content = content.strip()
    if not content:
        return None, "Message cannot be empty."
    if len(content) > MAX_MESSAGE_LENGTH:
        return None, f"Message is too long (max {MAX_MESSAGE_LENGTH} characters)."

    # Idempotency: a retried send with the same client id returns the existing message.
    if client_msg_id:
        existing = await session.scalar(
            select(Message).where(Message.sender_id == sender.id, Message.client_msg_id == client_msg_id)
        )
        if existing is not None:
            return existing, ""

    message = Message(
        conversation_id=conversation.id, sender_id=sender.id, content=content, client_msg_id=client_msg_id
    )
    session.add(message)
    conversation.last_message_at = _now()
    await session.flush()
    # Alert the recipient unless they muted this conversation. Delivery still happens.
    await create_new_message_notification(session, recipient.id, sender.id, conversation.id)
    await session.commit()
    return message, ""


async def load_history(
    session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID, before: uuid.UUID | None = None
) -> list[Message]:
    """Load up to HISTORY_PAGE_SIZE messages, newest first when `before` is given.

    Cursor-based: pass the oldest message id on screen to page backwards. Results
    are returned in chronological order. Messages the user deleted for themselves
    are excluded; a `before` id from another conversation is ignored.
    """
    member = await member_of(session, conversation_id, user_id)
    if member is None:
        return []
    deleted = (
        select(MessageDeletion.message_id).where(MessageDeletion.user_id == user_id).scalar_subquery()
    )
    stmt = select(Message).where(Message.conversation_id == conversation_id, Message.id.not_in(deleted))
    if before is not None:
        before_msg = await session.get(Message, before)
        if before_msg is not None and before_msg.conversation_id == conversation_id:
            stmt = stmt.where(Message.created_at < before_msg.created_at)
    stmt = stmt.order_by(Message.created_at.desc()).limit(HISTORY_PAGE_SIZE)
    rows = list((await session.scalars(stmt)).all())
    rows.reverse()
    return rows


async def mark_read(session: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID, up_to_message_id: uuid.UUID) -> bool:
    """Advance the reader cursor. Returns True if it actually changed."""
    member = await member_of(session, conversation_id, user_id)
    if member is None:
        return False
    target = await session.get(Message, up_to_message_id)
    if target is None or target.conversation_id != conversation_id:
        return False
    if member.last_read_message_id == up_to_message_id:
        return False
    member.last_read_message_id = up_to_message_id
    member.last_read_at = _now()
    await session.commit()
    return True


async def conversation_unread(session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """Unread count for one conversation: not mine, not deleted, not already read."""
    cursor = await session.scalar(
        select(ConversationMember.last_read_message_id).where(
            ConversationMember.conversation_id == conversation_id, ConversationMember.user_id == user_id
        )
    )
    cursor_time = None
    if cursor is not None:
        cursor_msg = await session.get(Message, cursor)
        cursor_time = cursor_msg.created_at if cursor_msg else None
    deleted = select(MessageDeletion.message_id).where(MessageDeletion.user_id == user_id).scalar_subquery()
    stmt = (
        select(func.count(Message.id))
        .where(Message.conversation_id == conversation_id, Message.sender_id != user_id, Message.id.not_in(deleted))
    )
    if cursor_time is not None:
        stmt = stmt.where(Message.created_at > cursor_time)
    return int(await session.scalar(stmt) or 0)


async def unread_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Total unread messages across all the user's conversations."""
    conversation_ids = list(
        (
            await session.scalars(
                select(ConversationMember.conversation_id).where(ConversationMember.user_id == user_id)
            )
        ).all()
    )
    total = 0
    for conv_id in conversation_ids:
        total += await conversation_unread(session, conv_id, user_id)
    return total


async def set_muted(session: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID, muted: bool) -> bool:
    member = await member_of(session, conversation_id, user_id)
    if member is None:
        return False
    member.muted = muted
    await session.commit()
    return True


async def delete_for_me(session: AsyncSession, user_id: uuid.UUID, message_id: uuid.UUID) -> bool:
    message = await session.get(Message, message_id)
    if message is None:
        return False
    member = await member_of(session, message.conversation_id, user_id)
    if member is None:
        return False
    existing = await session.scalar(
        select(MessageDeletion).where(MessageDeletion.message_id == message_id, MessageDeletion.user_id == user_id)
    )
    if existing is not None:
        return True
    session.add(MessageDeletion(message_id=message_id, user_id=user_id))
    await session.commit()
    return True


async def search_messages(session: AsyncSession, user_id: uuid.UUID, query: str, page: int = 1, per_page: int = 20) -> tuple[list[Message], int]:
    """Search the user's own conversations. Returns (messages, total)."""
    query = query.strip()
    if not query:
        return [], 0
    member_conv_ids = (
        select(ConversationMember.conversation_id).where(ConversationMember.user_id == user_id).scalar_subquery()
    )
    deleted = (
        select(MessageDeletion.message_id)
        .where(MessageDeletion.user_id == user_id)
        .scalar_subquery()
    )
    base = select(Message).where(
        Message.conversation_id.in_(member_conv_ids),
        Message.content.ilike(f"%{query}%"),
        Message.id.not_in(deleted),
    )
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = (
        await session.scalars(
            base.order_by(Message.created_at.desc()).offset((page - 1) * per_page).limit(per_page)
        )
    ).all()
    return list(rows), int(total or 0)


async def inbox(session: AsyncSession, user_id: uuid.UUID, query: str = "") -> list[dict]:
    """List conversations for the inbox, ordered by last activity."""
    member_conv_ids = select(ConversationMember.conversation_id).where(ConversationMember.user_id == user_id)
    stmt = (
        select(Conversation, ConversationMember)
        .join(ConversationMember, ConversationMember.conversation_id == Conversation.id)
        .where(ConversationMember.user_id == user_id)
        .order_by(Conversation.last_message_at.desc().nullslast(), Conversation.created_at.desc())
    )
    results = []
    for conversation, member in (await session.execute(stmt)).all():
        other_id = conversation.user_b_id if conversation.user_a_id == user_id else conversation.user_a_id
        other = await session.get(User, other_id)
        if other is None:
            continue
        if query and query.lower() not in (other.display_name or "").lower() and query.lower() not in (other.email or "").split("@")[0].lower():
            continue
        last_deleted = (
            select(MessageDeletion.message_id).where(MessageDeletion.user_id == user_id).scalar_subquery()
        )
        last = await session.scalar(
            select(Message)
            .where(Message.conversation_id == conversation.id, Message.id.not_in(last_deleted))
            .order_by(Message.created_at.desc())
            .limit(1)
        )
        unread = await conversation_unread(session, conversation.id, user_id)
        results.append(
            {
                "conversation": conversation,
                "member": other,
                "last_message": last,
                "unread": int(unread or 0),
                "muted": member.muted,
            }
        )
    return results


async def create_new_message_notification(session: AsyncSession, recipient_id: uuid.UUID, actor_id: uuid.UUID, conversation_id: uuid.UUID) -> None:
    member = await member_of(session, conversation_id, recipient_id)
    if member is not None and member.muted:
        return  # muted conversations suppress the optional new-message alert, not delivery
    session.add(
        Notification(
            recipient_id=recipient_id,
            actor_id=actor_id,
            type=NotificationType.NEW_MESSAGE,
            payload=json.dumps({"conversation_id": str(conversation_id)}),
        )
    )
    await session.flush()
