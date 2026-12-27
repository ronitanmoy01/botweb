"""Messaging business logic: conversations, messages, read receipts, mute, search.

A direct conversation is identified by its canonical participant pair, so both
users initiating at once converge on one row. Sending a message persists it to
the database *before* any real-time broadcast; the client request id makes a
retried send idempotent. Read receipts use a per-participant cursor rather than
one row per read operation.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, inspect as sa_inspect, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, lazyload, selectinload

from app.core.events import dispatcher, publish_event
from app.models.friends import UserBlock, pair_key
from app.models.messages import MessageReaction
from app.models.messaging import Conversation, ConversationMember, Message, MessageDeletion, Notification, NotificationType
from app.models.user import User
from app.services import social_permissions

MAX_MESSAGE_LENGTH = 4000
HISTORY_PAGE_SIZE = 30
REACTION_EMOJIS = ("👍", "❤️", "😂", "😮", "😢", "🔥", "✅", "👀")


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


async def _blocked_counterparty(session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """True when the caller and the other participant have a block between them.

    `load_history` only receives the conversation id, so the pair is resolved here.
    """
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        return True
    other_id = conversation.user_b_id if conversation.user_a_id == user_id else conversation.user_a_id
    return await social_permissions.is_blocked(session, user_id, other_id)


async def other_participant(session: AsyncSession, conversation: Conversation, user_id: uuid.UUID) -> User | None:
    other_id = conversation.user_b_id if conversation.user_a_id == user_id else conversation.user_a_id
    return await session.get(User, other_id)


async def message_payload(session: AsyncSession, message: Message) -> dict:
    """Serialize a message for SSE/JSON, including its reply preview and reactions.

    `reply_to` and `reactions` are ``lazy="selectin"``, so a message loaded by a
    query already has both. Only fall back to a query when the instance was just
    inserted (no relationship loaded), which is the send path alone.
    """
    unloaded = sa_inspect(message).unloaded
    reply_preview = None
    if message.reply_to_message_id is not None:
        if "reply_to" in unloaded:
            target = await session.get(Message, message.reply_to_message_id)
        else:
            target = message.reply_to
        if target is not None:
            reply_preview = target.content[:80]
    if "reactions" in unloaded:
        reactions = list(
            (
                await session.scalars(
                    select(MessageReaction).where(MessageReaction.message_id == message.id)
                )
            ).all()
        )
    else:
        reactions = message.reactions or []
    return {
        "message_id": str(message.id),
        "conversation_id": str(message.conversation_id),
        "sender_id": str(message.sender_id),
        "content": message.content,
        "created_at": message.created_at.isoformat() if message.created_at else None,
        "reply_to_message_id": str(message.reply_to_message_id) if message.reply_to_message_id else None,
        "reply_preview": reply_preview,
        "edited_at": message.edited_at.isoformat() if message.edited_at else None,
        "deleted_for_all_at": message.deleted_for_all_at.isoformat() if message.deleted_for_all_at else None,
        "reactions": [{"emoji": r.emoji, "user_id": str(r.user_id)} for r in reactions],
    }


async def send_message(
    session: AsyncSession,
    sender: User,
    conversation_id: uuid.UUID,
    content: str,
    client_msg_id: str | None = None,
    reply_to_message_id: uuid.UUID | None = None,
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

    # A reply must point at a message in this same conversation.
    if reply_to_message_id is not None:
        target = await session.get(Message, reply_to_message_id)
        if target is None or target.conversation_id != conversation.id or target.deleted_for_all_at is not None:
            return None, "Reply target not found in this conversation."

    message = Message(
        conversation_id=conversation.id,
        sender_id=sender.id,
        content=content,
        client_msg_id=client_msg_id,
        reply_to_message_id=reply_to_message_id,
    )
    session.add(message)
    conversation.last_message_at = _now()
    await session.flush()
    # Alert the recipient unless they muted this conversation. Delivery still happens.
    await create_new_message_notification(session, recipient.id, sender.id, conversation.id)
    await session.commit()

    payload = await message_payload(session, message)
    # A live stream for the recipient means the message reached their browser now.
    delivered_live = dispatcher.has_connection(recipient.id)
    await publish_event(
        session, recipient.id, "message.new", payload, f"msg:{message.id}:new", conversation.id
    )
    if delivered_live and message.delivered_at is None:
        message.delivered_at = _now()
        payload["delivered_at"] = message.delivered_at.isoformat()
        await session.commit()
        await publish_event(
            session,
            sender.id,
            "message.delivered",
            {"conversation_id": str(conversation.id), "message_id": str(message.id)},
            f"msg:{message.id}:delivered",
            conversation.id,
        )
    await publish_event(
        session,
        sender.id,
        "message.ack",
        {**payload, "client_msg_id": client_msg_id},
        f"msg:{message.id}:ack",
        conversation.id,
    )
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
    # A block outranks membership: the blocked party must not read the thread,
    # even though the membership row survives the block. Fail closed (empty page).
    if await _blocked_counterparty(session, conversation_id, user_id):
        return []
    deleted = (
        select(MessageDeletion.message_id).where(MessageDeletion.user_id == user_id).scalar_subquery()
    )
    stmt = select(Message).where(Message.conversation_id == conversation_id, Message.id.not_in(deleted))
    if before is not None:
        before_msg = await session.get(Message, before)
        if before_msg is not None and before_msg.conversation_id == conversation_id:
            # Composite (created_at, id) cursor, written out explicitly: a bare
            # created_at comparison repeats or skips messages that share a
            # timestamp. SQLite stores created_at as second-precision text
            # ('...:40') while SQLAlchemy binds datetimes with microseconds
            # ('...:40.000000'), so text comparison misfiles every tie — run
            # both sides through datetime() there. Postgres timestamps are
            # native and compare correctly as-is.
            if session.get_bind().dialect.name == "sqlite":
                col = func.datetime(Message.created_at)
                cursor = func.datetime(before_msg.created_at)
            else:
                col = Message.created_at
                cursor = before_msg.created_at
            stmt = stmt.where(or_(col < cursor, and_(col == cursor, Message.id < before_msg.id)))
    stmt = stmt.order_by(Message.created_at.desc(), Message.id.desc()).limit(HISTORY_PAGE_SIZE)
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
    # Tell the sender their message was seen. Best-effort: a missing conversation is not fatal.
    conversation = await session.get(Conversation, conversation_id)
    if conversation is not None:
        other = await other_participant(session, conversation, user_id)
        if other is not None:
            await publish_event(
                session,
                other.id,
                "message.read",
                {
                    "conversation_id": str(conversation_id),
                    "message_id": str(up_to_message_id),
                    "reader_id": str(user_id),
                },
                f"read:{conversation_id}:{user_id}:{up_to_message_id}",
                conversation_id,
            )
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


async def _unread_by_conversation(session: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """Per-conversation unread counts in one aggregate, for the inbox list."""
    cursor = aliased(Message)
    deleted = select(MessageDeletion.message_id).where(MessageDeletion.user_id == user_id).scalar_subquery()
    stmt = (
        select(Message.conversation_id, func.count(Message.id))
        .select_from(ConversationMember)
        .join(Message, Message.conversation_id == ConversationMember.conversation_id)
        .outerjoin(cursor, cursor.id == ConversationMember.last_read_message_id)
        .where(
            ConversationMember.user_id == user_id,
            Message.sender_id != user_id,
            Message.id.not_in(deleted),
            or_(cursor.created_at.is_(None), Message.created_at > cursor.created_at),
        )
        .group_by(Message.conversation_id)
    )
    return {row[0]: int(row[1] or 0) for row in (await session.execute(stmt)).all()}


async def _last_message_by_conversation(
    session: AsyncSession, conversation_ids: list[uuid.UUID], user_id: uuid.UUID
) -> dict[uuid.UUID, Message]:
    """Newest visible message per conversation, in one query (window function)."""
    if not conversation_ids:
        return {}
    deleted = select(MessageDeletion.message_id).where(MessageDeletion.user_id == user_id).scalar_subquery()
    ranked = (
        select(
            Message.id.label("message_id"),
            func.row_number()
            .over(partition_by=Message.conversation_id, order_by=[Message.created_at.desc(), Message.id.desc()])
            .label("rn"),
        )
        .where(Message.conversation_id.in_(conversation_ids), Message.id.not_in(deleted))
        .subquery()
    )
    stmt = (
        select(Message)
        .where(Message.id.in_(select(ranked.c.message_id).where(ranked.c.rn == 1)))
        # The inbox shows only content + timestamp; skip the selectin loads.
        .options(lazyload(Message.reply_to), lazyload(Message.reactions))
    )
    return {message.conversation_id: message for message in (await session.scalars(stmt)).all()}


def unread_count_query(user_id: uuid.UUID):
    """The header-badge aggregate as a selectable, so callers can batch it.

    One aggregate query instead of a loop: this runs on every signed-in request.
    """
    cursor = aliased(Message)
    deleted = select(MessageDeletion.message_id).where(MessageDeletion.user_id == user_id).scalar_subquery()
    return (
        select(func.count(Message.id))
        .select_from(ConversationMember)
        .join(Message, Message.conversation_id == ConversationMember.conversation_id)
        .outerjoin(cursor, cursor.id == ConversationMember.last_read_message_id)
        .where(
            ConversationMember.user_id == user_id,
            Message.sender_id != user_id,
            Message.id.not_in(deleted),
            or_(cursor.created_at.is_(None), Message.created_at > cursor.created_at),
        )
    )


async def unread_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Total unread messages across all the user's conversations."""
    return int(await session.scalar(unread_count_query(user_id)) or 0)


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
    """Search the user's own conversations. Returns (messages, total).

    Conversations with a blocked counterparty are excluded: a block outranks
    membership, so blocked threads must not surface in search or its totals.
    """
    query = query.strip()
    if not query:
        return [], 0
    # A block outranks membership, in either direction.
    blocked_ids = select(UserBlock.blocked_id).where(UserBlock.blocker_id == user_id).scalar_subquery()
    blocker_ids = select(UserBlock.blocker_id).where(UserBlock.blocked_id == user_id).scalar_subquery()
    blocked_conversations = select(Conversation.id).where(
        or_(
            Conversation.user_a_id.in_(blocked_ids),
            Conversation.user_b_id.in_(blocked_ids),
            Conversation.user_a_id.in_(blocker_ids),
            Conversation.user_b_id.in_(blocker_ids),
        )
    )
    member_conv_ids = (
        select(ConversationMember.conversation_id)
        .where(ConversationMember.user_id == user_id)
        .where(~ConversationMember.conversation_id.in_(blocked_conversations))
        .scalar_subquery()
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
    """List conversations for the inbox, ordered by last activity.

    Batched: the old loop ran ~8 queries per conversation (other user, last
    message, unread cursor, unread count, presence). Now it is five queries total
    no matter how many conversations the user has.
    """
    stmt = (
        select(Conversation, ConversationMember)
        .join(ConversationMember, ConversationMember.conversation_id == Conversation.id)
        .where(ConversationMember.user_id == user_id)
        .order_by(Conversation.last_message_at.desc().nullslast(), Conversation.created_at.desc())
    )
    rows = (await session.execute(stmt)).all()
    if not rows:
        return []
    other_ids = [c.user_b_id if c.user_a_id == user_id else c.user_a_id for c, _ in rows]
    others = {u.id: u for u in (await session.scalars(select(User).where(User.id.in_(other_ids)))).all()}
    needle = query.lower()
    kept = [
        (conversation, member, others[other_id])
        for conversation, member in rows
        if (other_id := (conversation.user_b_id if conversation.user_a_id == user_id else conversation.user_a_id)) in others
        and (
            not needle
            or needle in (others[other_id].display_name or "").lower()
            or needle in (others[other_id].email or "").split("@")[0].lower()
        )
    ]
    if not kept:
        return []
    conversation_ids = [conversation.id for conversation, _, _ in kept]
    unread = await _unread_by_conversation(session, user_id)
    last = await _last_message_by_conversation(session, conversation_ids, user_id)
    from app.services import presence

    online = await presence.is_online_live_many(session, [other.id for _, _, other in kept])
    return [
        {
            "conversation": conversation,
            "member": other,
            "last_message": last.get(conversation.id),
            "unread": unread.get(conversation.id, 0),
            "muted": member.muted,
            "online": online.get(other.id, False),
        }
        for conversation, member, other in kept
    ]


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


async def edit_message(session: AsyncSession, user: User, message_id: uuid.UUID, content: str) -> tuple[bool, str]:
    """Author edits their own message at any time. Returns (ok, error)."""
    message = await session.get(Message, message_id)
    if message is None:
        return False, "Message not found."
    if message.sender_id != user.id:
        return False, "You can only edit your own messages."
    if message.deleted_for_all_at is not None:
        return False, "That message was deleted."
    # No time limit: the author may edit any own message, whenever. The client no
    # longer enforces an edit window either, so old messages stay editable.
    content = content.strip()
    if not content:
        return False, "Message cannot be empty."
    if len(content) > MAX_MESSAGE_LENGTH:
        return False, f"Message is too long (max {MAX_MESSAGE_LENGTH} characters)."

    conversation = await session.get(Conversation, message.conversation_id)
    other = await other_participant(session, conversation, user.id) if conversation else None

    message.content = content
    message.edited_at = _now()
    await session.commit()

    if conversation is not None and other is not None:
        await publish_event(
            session,
            other.id,
            "message.edit",
            {
                "conversation_id": str(message.conversation_id),
                "message_id": str(message.id),
                "content": message.content,
                "edited_at": message.edited_at.isoformat() if message.edited_at else None,
            },
            f"edit:{message.id}:{message.edited_at.isoformat()}",
            message.conversation_id,
        )
    return True, ""


async def delete_message(
    session: AsyncSession, user: User, message_id: uuid.UUID, scope: str
) -> tuple[bool, str]:
    """Delete for the caller (scope 'me') or for both participants ('everyone', author only)."""
    message = await session.get(Message, message_id)
    if message is None:
        return False, "Message not found."
    if await member_of(session, message.conversation_id, user.id) is None:
        return False, "You are not a participant in this conversation."

    if scope == "everyone":
        if message.sender_id != user.id:
            return False, "You can only delete your own messages for everyone."
        if message.deleted_for_all_at is not None:
            return True, ""
        conversation = await session.get(Conversation, message.conversation_id)
        other = await other_participant(session, conversation, user.id) if conversation else None
        message.deleted_for_all_at = _now()
        await session.commit()
        if conversation is not None and other is not None:
            await publish_event(
                session,
                other.id,
                "message.deleted",
                {
                    "conversation_id": str(message.conversation_id),
                    "message_id": str(message.id),
                    "scope": "everyone",
                },
                f"del:{message.id}:all",
                message.conversation_id,
            )
        return True, ""

    await delete_for_me(session, user.id, message_id)
    return True, ""


async def toggle_reaction(
    session: AsyncSession, user: User, message_id: uuid.UUID, emoji: str, add: bool
) -> tuple[bool, str]:
    """Add or remove the caller's emoji reaction. Returns (ok, error)."""
    if emoji not in REACTION_EMOJIS:
        return False, "That emoji is not allowed."
    message = await session.get(Message, message_id)
    if message is None:
        return False, "Message not found."
    if await member_of(session, message.conversation_id, user.id) is None:
        return False, "You are not a participant in this conversation."
    # Block outranks membership, mirroring send_message: a blocked counterparty
    # must not let the caller add or remove reactions on the thread.
    conversation = await session.get(Conversation, message.conversation_id)
    other = await other_participant(session, conversation, user.id) if conversation else None
    if other is not None and await social_permissions.is_blocked(session, user.id, other.id):
        return False, "You are not a participant in this conversation."
    if message.deleted_for_all_at is not None:
        return False, "That message was deleted."

    existing = await session.scalar(
        select(MessageReaction).where(MessageReaction.message_id == message.id, MessageReaction.user_id == user.id)
    )
    if add:
        if existing is not None and existing.emoji == emoji:
            return True, ""
        if existing is not None:
            existing.emoji = emoji
        else:
            session.add(MessageReaction(message_id=message.id, user_id=user.id, emoji=emoji))
    else:
        if existing is None or existing.emoji != emoji:
            return True, ""
        await session.delete(existing)
    await session.commit()

    if other is not None:
        await publish_event(
            session,
            other.id,
            "message.reaction",
            {
                "conversation_id": str(message.conversation_id),
                "message_id": str(message.id),
                "emoji": emoji,
                "user_id": str(user.id),
                "action": "add" if add else "remove",
            },
            f"react:{message.id}:{user.id}:{emoji}:{'add' if add else 'remove'}",
            message.conversation_id,
        )
    return True, ""
