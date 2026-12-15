"""Server-Sent Events: the durable event outbox and the in-process dispatcher.

``publish_event`` is the one write path every mutation uses. It inserts a
``MessageEvent`` row and commits it **in the same transaction** as the domain
change, then hands the row to the dispatcher on a best-effort basis. The row is
therefore both the replay log and the SSE ``id:`` namespace: a client that
reconnects with ``Last-Event-ID`` is caught up from Postgres, and a crash after
commit loses no event.

Only durable events are written here. Typing and presence are ephemeral: they go
straight to ``publish`` with no row and no ``id:``, so they are never replayed.

State is in-process, matching the single-worker deployment. ``EventDispatcher``
is the seam a Redis Pub/Sub implementation slots into later.
"""

import asyncio
import json
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.messages import MessageEvent

QUEUE_MAXSIZE = 100
EVENT_RETENTION_DAYS = 7


class EventDispatcher(Protocol):
    """Delivery seam. One instance per process; Redis Pub/Sub can implement it later."""

    def publish(self, user_id: uuid.UUID, event: dict) -> int: ...

    def subscribe(self, user_id: uuid.UUID) -> asyncio.Queue: ...

    def unsubscribe(self, user_id: uuid.UUID, queue: asyncio.Queue) -> None: ...

    def has_connection(self, user_id: uuid.UUID) -> bool: ...


class InMemoryDispatcher:
    """One queue per live SSE connection, so every open tab receives every event."""

    def __init__(self, maxsize: int = QUEUE_MAXSIZE) -> None:
        self._queues: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._maxsize = maxsize

    def publish(self, user_id: uuid.UUID, event: dict) -> int:
        """Deliver to every live queue for the user. Returns how many accepted it."""
        queues = self._queues.get(str(user_id))
        if not queues:
            return 0
        delivered = 0
        for queue in list(queues):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Keep the newest event: a slow reader loses the stalest one, and
                # Last-Event-ID replay restores anything it missed on reconnect.
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    continue
            delivered += 1
        return delivered

    def subscribe(self, user_id: uuid.UUID) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._maxsize)
        self._queues[str(user_id)].add(queue)
        return queue

    def unsubscribe(self, user_id: uuid.UUID, queue: asyncio.Queue) -> None:
        key = str(user_id)
        queues = self._queues.get(key)
        if queues is None:
            return
        queues.discard(queue)
        if not queues:
            self._queues.pop(key, None)

    def has_connection(self, user_id: uuid.UUID) -> bool:
        return bool(self._queues.get(str(user_id)))


dispatcher: EventDispatcher = InMemoryDispatcher()


def format_sse(event_type: str, data: dict[str, Any], event_id: int | str | None = None) -> str:
    """Frame one SSE message. No ``id:`` line means the browser never replays it."""
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_type}")
    lines.append(f"data: {json.dumps(data, default=str)}")
    return "\n".join(lines) + "\n\n"


def heartbeat() -> str:
    """SSE comment. Keeps proxies from timing the stream out; invisible to EventSource."""
    return ": ping\n\n"


async def publish_event(
    session: AsyncSession,
    recipient_id: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
    dedupe_key: str,
    conversation_id: uuid.UUID | None = None,
    event_dispatcher: EventDispatcher | None = None,
) -> MessageEvent | None:
    """Persist a durable event and notify live connections. Commits the session.

    The commit covers whatever else the caller staged on ``session`` — message,
    notification, cursor — so the event and its cause land atomically. A duplicate
    ``dedupe_key`` means this event was already published (retry, reconnect race)
    and is skipped entirely: no second row and no second delivery.
    """
    existing = await session.scalar(select(MessageEvent.id).where(MessageEvent.dedupe_key == dedupe_key))
    if existing is not None:
        await session.commit()
        return None

    event = MessageEvent(
        kind=kind,
        dedupe_key=dedupe_key,
        recipient_id=recipient_id,
        conversation_id=conversation_id,
        payload=payload,
    )
    session.add(event)
    await session.flush()  # assigns the autoincrement id used as the SSE id:
    await session.commit()
    (event_dispatcher or dispatcher).publish(
        recipient_id, {"id": event.id, "type": kind, "data": payload}
    )
    return event


async def replay_events(session: AsyncSession, recipient_id: uuid.UUID, after_id: int) -> list[MessageEvent]:
    """Events missed since ``after_id``, oldest first. Served by (recipient_id, id)."""
    rows = await session.scalars(
        select(MessageEvent)
        .where(MessageEvent.recipient_id == recipient_id, MessageEvent.id > after_id)
        .order_by(MessageEvent.id.asc())
        .limit(500)
    )
    return list(rows.all())


async def prune_events(session: AsyncSession, days: int = EVENT_RETENTION_DAYS) -> int:
    """Drop events past the retention window; older clients fall back to history sync."""
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    result = await session.execute(delete(MessageEvent).where(MessageEvent.created_at < cutoff))
    await session.commit()
    return result.rowcount or 0
