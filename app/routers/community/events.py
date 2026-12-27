"""Server-Sent Events stream: GET /api/events/stream

One authenticated stream per browser tab carries every event for the signed-in
user — messages, receipts, typing, presence, notifications. The client tags each
event with its conversation and routes it.

Authentication is the normal session cookie, so no token ever appears in a URL.
On reconnect the browser sends ``Last-Event-ID`` and the stream replays the
missed events from Postgres before switching to live delivery.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import SessionLocal, get_session
from app.core.events import dispatcher, format_sse, heartbeat, replay_events
from app.core.ratelimit import exempt
from app.dependencies.auth import get_current_user
from app.models.user import User
from app.services import presence

router = APIRouter(include_in_schema=False)
logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 15


async def _event_stream(user_id: uuid.UUID, last_event_id: int | None) -> AsyncIterator[str]:
    """Yield SSE frames for one user. Factored out so tests can iterate it directly."""
    yield format_sse("connection.ready", {"user_id": str(user_id)})

    # Replay first: the durable log is the source of truth for what was missed.
    if last_event_id is not None:
        try:
            async with SessionLocal() as session:
                for event in await replay_events(session, user_id, last_event_id):
                    yield format_sse(event.kind, event.payload, event_id=event.id)
        except Exception:  # noqa: BLE001 - a replay failure must not kill the stream
            logger.exception("SSE replay failed for user %s", user_id)

    queue = dispatcher.subscribe(user_id)
    # This is a new live connection: tell the user's conversation partners their
    # dot should go green. Ephemeral, never persisted, never replayed.
    try:
        async with SessionLocal() as session:
            partners = await presence.conversation_partners(session, user_id)
        presence.broadcast_presence(user_id, True, partners)
    except Exception:  # noqa: BLE001 - a presence miss must not break the stream
        logger.exception("Presence connect broadcast failed for %s", user_id)

    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
            except asyncio.TimeoutError:
                yield heartbeat()
                # A connected user stays online: touch() is what keeps
                # last_seen_at inside PRESENCE_GRACE_SECONDS. Without this the
                # DB row goes stale after 90s and the member list / conversation
                # header fall back to "offline" while the SSE stream is still
                # open. Best-effort: a DB hiccup must not kill the stream.
                try:
                    async with SessionLocal() as session:
                        await presence.touch(session, user_id)
                except Exception:  # noqa: BLE001 - heartbeat must never break the stream
                    logger.exception("Presence heartbeat failed for %s", user_id)
                continue
            yield format_sse(event["type"], event["data"], event_id=event.get("id"))
    except asyncio.CancelledError:
        raise
    finally:
        dispatcher.unsubscribe(user_id, queue)
        # Last connection for this user: mark them offline so the directory is right.
        # Shielding lets the DB cleanup finish when a client disconnect cancels the
        # stream; otherwise asyncpg's terminate is cancelled and SQLAlchemy logs
        # "Exception terminating connection".
        if not dispatcher.has_connection(user_id):
            with anyio.CancelScope(shield=True):
                try:
                    async with SessionLocal() as session:
                        await presence.set_online(session, user_id, False)
                        partners = await presence.conversation_partners(session, user_id)
                    presence.broadcast_presence(user_id, False, partners)
                except Exception:  # noqa: BLE001 - a failed offline write must not leak the session
                    logger.exception("Presence offline write failed for %s", user_id)


@router.get("/api/events/stream")
@exempt
async def event_stream(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Stream events for the signed-in user. Anonymous callers get 401 before streaming."""
    if user is None:
        return JSONResponse({"error": "Sign in required."}, status_code=401)

    raw_last = request.headers.get("last-event-id") or request.query_params.get("last_event_id")
    last_event_id: int | None = None
    if raw_last:
        try:
            last_event_id = int(raw_last)
        except (TypeError, ValueError):
            last_event_id = None

    # Best-effort presence heartbeat; a DB hiccup must not break the stream.
    try:
        await presence.touch(session, user.id)
    except Exception:  # noqa: BLE001
        logger.exception("Presence touch failed for %s", user.id)
    # Hand the pooled connection back BEFORE streaming. FastAPI keeps a request
    # scoped yield dependency open until the response finishes, so without this
    # every open tab held one connection for the life of its stream and starved
    # the pool for every other request. The app-level get_current_user shares
    # this same session, and close() is idempotent, so its teardown is unaffected.
    # _event_stream opens its own short sessions.
    await session.close()

    return StreamingResponse(
        _event_stream(user.id, last_event_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
