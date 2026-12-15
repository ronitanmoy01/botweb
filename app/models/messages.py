"""SSE event outbox and message reactions.

``MessageEvent`` is both the transactional outbox and the single SSE event-ID
namespace: one row per recipient per durable event, written in the same
transaction as the domain change. The SSE ``id:`` field is its autoincrement
``id``, so replay is a single indexed query (``id > :last AND recipient = me``).
Typing and presence events are never written here and carry no ``id:``, so they
are never replayed.
"""

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class MessageReaction(Base):
    """Emoji reaction on a message. One per (message, user, emoji)."""

    __tablename__ = "message_reactions"
    __table_args__ = (UniqueConstraint("message_id", "user_id", "emoji", name="uq_message_reaction"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    emoji: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # Back-ref for Message.reactions (lives in messaging.py; string target avoids a circular import).
    message: Mapped["Message"] = relationship("Message", back_populates="reactions")


class MessageEvent(Base):
    """Durable per-recipient event log; the outbox and the SSE ``id:`` source."""

    __tablename__ = "message_events"
    __table_args__ = (
        Index("ix_message_events_recipient_id_id", "recipient_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    dedupe_key: Mapped[str] = mapped_column(String(191), unique=True, index=True)
    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), default=None)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
