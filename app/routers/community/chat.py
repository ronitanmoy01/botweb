"""Real-time WebSocket chat endpoint: /ws/chat/

Handles connection lifecycle, heartbeats, message sending, read receipts, typing
indicators, and presence. Every event is validated, and block/privacy rules are
rechecked on every relevant action, even for already-open sockets.
"""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.core.websocket import manager
from app.dependencies.websocket_auth import authenticate_websocket
from app.services import chat_events, friends, messaging, presence, social_permissions

router = APIRouter(include_in_schema=False)
logger = logging.getLogger(__name__)

HEARTBEAT_INTERVAL = 30
TYPING_THROTTLE_SECONDS = 2.0

# user_id -> (conversation_id, last typing.start sent at)
_last_typing: dict[str, tuple[str, float]] = {}


@router.websocket("/ws/chat/")
async def chat_endpoint(websocket: WebSocket) -> None:
    user, session, error = await authenticate_websocket(websocket)
    if user is None or session is None:
        await websocket.close(code=1008, reason=error)
        return

    await manager.connect(user.id, websocket)
    await presence.set_online(session, user.id, True)

    # Send connection.ready
    await websocket.send_json(chat_events.envelope("connection.ready", {"user_id": str(user.id)}))

    heartbeat_task = asyncio.create_task(_heartbeat_loop(websocket, user.id))
    try:
        while True:
            raw = await websocket.receive_text()
            await _handle_event(websocket, user, session, raw)
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        logger.exception("WebSocket error for user %s", user.id)
    finally:
        heartbeat_task.cancel()
        was_last = await manager.disconnect(user.id, websocket)
        if was_last:
            _last_typing.pop(str(user.id), None)
            try:
                await presence.set_online(session, user.id, False)
            except Exception:  # noqa: BLE001 - a failed offline write must not leak the session
                logger.exception("Presence offline write failed for %s", user.id)
        await session.close()


async def _heartbeat_loop(websocket: WebSocket, user_id: uuid.UUID) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL)
        try:
            await websocket.send_json(chat_events.envelope("heartbeat.ping", {}))
        except Exception:  # noqa: BLE001
            break


async def _handle_event(websocket: WebSocket, user, session, raw: str) -> None:
    try:
        event = chat_events.InboundEvent.model_validate_json(raw)
    except (ValidationError, json.JSONDecodeError):
        await websocket.send_json(chat_events.envelope("error", {"message": "Invalid event."}))
        return

    if event.type == "heartbeat.ping":
        await websocket.send_json(chat_events.envelope("heartbeat.pong", {}))
    elif event.type == "message.send":
        await _handle_message_send(websocket, user, session, event)
    elif event.type == "message.read":
        await _handle_message_read(websocket, user, session, event)
    elif event.type == "typing.start":
        await _handle_typing(websocket, user, session, event, True)
    elif event.type == "typing.stop":
        await _handle_typing(websocket, user, session, event, False)
    else:
        await websocket.send_json(chat_events.envelope("error", {"message": "Unknown event type."}))


async def _handle_message_send(websocket: WebSocket, user, session, event) -> None:
    try:
        payload = chat_events.MessageSendPayload.model_validate(event.data)
    except ValidationError:
        await websocket.send_json(chat_events.envelope("error", {"message": "Invalid message.send payload."}))
        return

    conversation_id = uuid.UUID(payload.conversation_id)
    conversation = await messaging.conversation_for_user(session, conversation_id, user.id)
    if conversation is None:
        await websocket.send_json(chat_events.envelope("error", {"message": "Not a participant."}))
        return

    other = await messaging.other_participant(session, conversation, user.id)
    if other is None or not await social_permissions.can_message(session, user, other):
        await websocket.send_json(chat_events.envelope("error", {"message": "Cannot send messages."}))
        return

    # Persist message BEFORE broadcasting.
    message, err = await messaging.send_message(session, user, conversation_id, payload.content, payload.client_msg_id)
    if message is None:
        await websocket.send_json(chat_events.envelope("error", {"message": err}))
        return

    delivered = await manager.send_to_user(
        other.id,
        chat_events.envelope(
            "message.new",
            {
                "conversation_id": str(conversation_id),
                "message_id": str(message.id),
                "sender_id": str(user.id),
                "content": message.content,
                "created_at": message.created_at.isoformat(),
            },
        ),
    )
    if delivered > 0 and message.delivered_at is None:
        message.delivered_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        # Tell the sender their message reached the recipient's socket.
        await websocket.send_json(
            chat_events.envelope(
                "message.delivered",
                {"conversation_id": str(conversation_id), "message_id": str(message.id)},
            )
        )
    # Ack sender regardless: the message is persisted. Include the full message
    # so the sender's client can render it immediately (no reload).
    await websocket.send_json(
        chat_events.envelope(
            "message.ack",
            {
                "conversation_id": str(conversation_id),
                "message_id": str(message.id),
                "client_msg_id": payload.client_msg_id,
                "sender_id": str(user.id),
                "content": message.content,
                "created_at": message.created_at.isoformat(),
            },
        )
    )


async def _handle_message_read(websocket: WebSocket, user, session, event) -> None:
    try:
        payload = chat_events.MessageReadPayload.model_validate(event.data)
    except ValidationError:
        return

    conversation_id = uuid.UUID(payload.conversation_id)
    message_id = uuid.UUID(payload.message_id)
    changed = await messaging.mark_read(session, user.id, conversation_id, message_id)
    if not changed:
        return

    conversation = await messaging.conversation_for_user(session, conversation_id, user.id)
    if conversation is None:
        return
    other = await messaging.other_participant(session, conversation, user.id)
    if other is None:
        return

    # Notify sender their message was read.
    await manager.send_to_user(
        other.id,
        chat_events.envelope(
            "message.read",
            {"conversation_id": str(conversation_id), "message_id": str(message_id), "reader_id": str(user.id)},
        ),
    )


async def _handle_typing(websocket: WebSocket, user, session, event, is_typing: bool) -> None:
    try:
        payload = chat_events.TypingPayload.model_validate(event.data)
    except ValidationError:
        return

    conversation_id = uuid.UUID(payload.conversation_id)
    conversation = await messaging.conversation_for_user(session, conversation_id, user.id)
    if conversation is None:
        return
    other = await messaging.other_participant(session, conversation, user.id)
    if other is None:
        return
    if await social_permissions.is_blocked(session, user.id, other.id):
        return

    # Throttle only repeated typing.start; typing.stop always passes through.
    now = asyncio.get_running_loop().time()
    if is_typing:
        key = str(user.id)
        last = _last_typing.get(key)
        if last is not None and last[0] == str(conversation_id) and now - last[1] < TYPING_THROTTLE_SECONDS:
            return
        _last_typing[key] = (str(conversation_id), now)
    else:
        _last_typing.pop(str(user.id), None)

    await manager.send_to_user(
        other.id,
        chat_events.envelope(
            "typing.start" if is_typing else "typing.stop",
            {"conversation_id": str(conversation_id), "user_id": str(user.id)},
        ),
    )
