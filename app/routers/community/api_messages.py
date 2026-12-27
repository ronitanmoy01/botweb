"""JSON mutation endpoints for messaging: send, edit, delete, reactions, typing,
read receipts, presence and history sync.

Every route is POSTed from the client with a JSON body carrying ``csrf_token``
(validated against the session cookie). Every route re-checks membership and
block state — the client is never trusted. These return JSON, unlike the
server-rendered /messages/ routes, which stay as the no-JS fallback.
"""

import logging
import time
import uuid
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.events import dispatcher
from app.core.ratelimit import auth_only, limit
from app.dependencies.auth import check_csrf, get_current_user
from app.models.messaging import Conversation
from app.models.user import User
from app.services import messaging, presence, social_permissions

router = APIRouter(include_in_schema=False)
logger = logging.getLogger(__name__)

# Per-user in-memory throttles. Fine for the single-process deployment.
# Slightly under the client's 2s renewal cadence so a renew at 2.0s is never dropped.
TYPING_THROTTLE_SECONDS = 1.5
_SEND_WINDOW_SECONDS = 60.0
_SEND_MAX_PER_WINDOW = 30
_typing_last: dict[str, float] = {}
_send_bucket: dict[str, list[float]] = {}


def _json(payload: dict[str, Any], status_code: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status_code)


async def _body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return body if isinstance(body, dict) else {}


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


async def _ctx(request: Request, session: AsyncSession):
    """Validate CSRF and return the user, or a JSONResponse to return instead."""
    body = await _body(request)
    check_csrf(request, str(body.get("csrf_token", "")))
    # The app-level Depends(get_current_user) already loaded the user and its
    # badge counts on this same session; re-running it repeated every query.
    user = getattr(request.state, "current_user", None)
    if user is None:
        return None, body, _json({"ok": False, "error": "Sign in required."}, 401)
    return user, body, None


async def _other(session: AsyncSession, conversation_id: UUID, user_id: UUID) -> User | None:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        return None
    return await messaging.other_participant(session, conversation, user_id)


def _send_rate_limit(user_id: UUID) -> bool:
    now = time.monotonic()
    window = [t for t in _send_bucket.get(str(user_id), []) if now - t < _SEND_WINDOW_SECONDS]
    if len(window) >= _SEND_MAX_PER_WINDOW:
        _send_bucket[str(user_id)] = window
        return False
    window.append(now)
    _send_bucket[str(user_id)] = window
    return True


@router.post("/api/messages/send")
@limit("30/minute;300/hour", key_func=auth_only, scope="message_send", error_message="You're sending messages too fast. Slow down a little.")
async def send_message(request: Request, session: AsyncSession = Depends(get_session)):
    body = await _body(request)
    check_csrf(request, str(body.get("csrf_token", "")))
    user = getattr(request.state, "current_user", None)
    if user is None:
        return _json({"ok": False, "error": "Sign in required."}, 401)
    if not _send_rate_limit(user.id):
        return _json({"ok": False, "error": "Sending too fast. Slow down a little."}, 429)

    conversation_id = _uuid(body.get("conversation_id"))
    content = str(body.get("content", ""))
    client_msg_id = body.get("client_msg_id")
    reply_to = _uuid(body.get("reply_to_message_id")) if body.get("reply_to_message_id") else None
    if conversation_id is None:
        return _json({"ok": False, "error": "Invalid conversation."}, 400)

    message, error = await messaging.send_message(
        session, user, conversation_id, content, str(client_msg_id)[:64] if client_msg_id else None, reply_to
    )
    if message is None:
        return _json({"ok": False, "error": error}, 400)

    # Notify the sender too, so every tab can reconcile its own optimistic state.
    # send_message already built this payload for the ack event; rebuild is one
    # query for reactions only (reply_to/reactions are loaded on the instance).
    payload = await messaging.message_payload(session, message)
    return _json({"ok": True, "message": {**payload, "client_msg_id": client_msg_id}})


@router.post("/api/messages/edit")
@limit("20/minute", key_func=auth_only, scope="message_edit")
async def edit_message(request: Request, session: AsyncSession = Depends(get_session)):
    user, body, err = await _ctx(request, session)
    if err:
        return err
    message_id = _uuid(body.get("message_id"))
    if message_id is None:
        return _json({"ok": False, "error": "Invalid message id."}, 400)
    ok, error = await messaging.edit_message(session, user, message_id, str(body.get("content", "")))
    return _json({"ok": ok, "error": error} if not ok else {"ok": True})


@router.post("/api/messages/delete")
@limit("20/minute", key_func=auth_only, scope="message_delete")
async def delete_message(request: Request, session: AsyncSession = Depends(get_session)):
    user, body, err = await _ctx(request, session)
    if err:
        return err
    message_id = _uuid(body.get("message_id"))
    scope = str(body.get("scope", "me"))
    if message_id is None:
        return _json({"ok": False, "error": "Invalid message id."}, 400)
    if scope not in ("me", "everyone"):
        return _json({"ok": False, "error": "scope must be 'me' or 'everyone'."}, 400)
    ok, error = await messaging.delete_message(session, user, message_id, scope)
    return _json({"ok": ok, "error": error} if not ok else {"ok": True})


@router.post("/api/messages/reactions")
@limit("60/minute", key_func=auth_only, scope="message_reactions")
async def reactions(request: Request, session: AsyncSession = Depends(get_session)):
    user, body, err = await _ctx(request, session)
    if err:
        return err
    message_id = _uuid(body.get("message_id"))
    emoji = str(body.get("emoji", ""))
    action = str(body.get("action", "add"))
    if message_id is None:
        return _json({"ok": False, "error": "Invalid message id."}, 400)
    if action not in ("add", "remove"):
        return _json({"ok": False, "error": "action must be 'add' or 'remove'."}, 400)
    ok, error = await messaging.toggle_reaction(session, user, message_id, emoji, action == "add")
    return _json({"ok": ok, "error": error} if not ok else {"ok": True})


@router.post("/api/messages/typing")
@limit("120/minute", key_func=auth_only, scope="message_typing")
async def typing(request: Request, session: AsyncSession = Depends(get_session)):
    user, body, err = await _ctx(request, session)
    if err:
        return err
    conversation_id = _uuid(body.get("conversation_id"))
    if conversation_id is None:
        return _json({"ok": False, "error": "Invalid conversation."}, 400)
    member = await messaging.member_of(session, conversation_id, user.id)
    if member is None:
        return _json({"ok": False, "error": "Not a participant."}, 403)
    other = await _other(session, conversation_id, user.id)
    if other is None or await social_permissions.is_blocked(session, user.id, other.id):
        return _json({"ok": False, "error": "Cannot message this user."}, 403)

    is_typing = bool(body.get("typing", True))
    if is_typing:
        now = time.monotonic()
        last = _typing_last.get(str(user.id))
        if last is not None and now - last < TYPING_THROTTLE_SECONDS:
            return _json({"ok": True, "throttled": True})
        _typing_last[str(user.id)] = now
    else:
        _typing_last.pop(str(user.id), None)

    # Typing is ephemeral: delivered live, never persisted, no SSE id.
    dispatcher.publish(other.id, {"type": "message.typing", "data": {
        "conversation_id": str(conversation_id),
        "user_id": str(user.id),
        "typing": is_typing,
    }})
    return _json({"ok": True})


@router.post("/api/messages/read")
@limit("120/minute", key_func=auth_only, scope="message_read")
async def mark_read(request: Request, session: AsyncSession = Depends(get_session)):
    user, body, err = await _ctx(request, session)
    if err:
        return err
    conversation_id = _uuid(body.get("conversation_id"))
    message_id = _uuid(body.get("message_id"))
    if conversation_id is None or message_id is None:
        return _json({"ok": False, "error": "Invalid ids."}, 400)
    changed = await messaging.mark_read(session, user.id, conversation_id, message_id)
    return _json({"ok": True, "changed": changed})


@router.post("/api/messages/presence")
@limit("120/minute", key_func=auth_only, scope="message_presence")
async def presence_touch(request: Request, session: AsyncSession = Depends(get_session)):
    user, body, err = await _ctx(request, session)
    if err:
        return err
    await presence.touch(session, user.id)
    return _json({"ok": True, "online": True})


@router.post("/api/messages/sync")
@limit("120/minute", key_func=auth_only, scope="message_sync")
async def sync(request: Request, session: AsyncSession = Depends(get_session)):
    user, body, err = await _ctx(request, session)
    if err:
        return err
    conversation_id = _uuid(body.get("conversation_id"))
    if conversation_id is None:
        return _json({"ok": False, "error": "Invalid conversation."}, 400)
    if await messaging.member_of(session, conversation_id, user.id) is None:
        return _json({"ok": False, "error": "Not a participant."}, 403)

    before = _uuid(body.get("before")) if body.get("before") else None
    page = await messaging.load_history(session, conversation_id, user.id, before=before)
    messages = []
    for message in page:
        payload = await messaging.message_payload(session, message)
        if message.deleted_for_all_at is not None:
            payload["content"] = ""
        messages.append(payload)
    return _json({"ok": True, "messages": messages, "has_more": len(page) >= messaging.HISTORY_PAGE_SIZE})
