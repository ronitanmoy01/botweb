"""WebSocket event protocol: Pydantic payload schemas and the event envelope.

Every inbound event is validated against a strict schema before it touches the
database. Every outbound event uses the same envelope shape so the client has a
single parser. All timestamps are ISO-8601 UTC.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def envelope(event_type: str, data: dict[str, Any], event_id: str | None = None) -> dict[str, Any]:
    """Build the standard outbound event envelope."""
    return {
        "type": event_type,
        "event_id": event_id or uuid.uuid4().hex,
        "timestamp": utc_now_iso(),
        "data": data,
    }


# ---- Inbound event schemas ----

class MessageSendPayload(BaseModel):
    conversation_id: str
    content: str = Field(min_length=1, max_length=4000)
    client_msg_id: str | None = Field(default=None, max_length=64)


class MessageReadPayload(BaseModel):
    conversation_id: str
    message_id: str


class TypingPayload(BaseModel):
    conversation_id: str


class InboundEvent(BaseModel):
    type: Literal[
        "heartbeat.ping",
        "message.send",
        "message.read",
        "typing.start",
        "typing.stop",
    ]
    event_id: str | None = None
    timestamp: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("data")
    @classmethod
    def _bound_payload(cls, v: dict[str, Any]) -> dict[str, Any]:
        # Reject oversized payloads early.
        if len(str(v)) > 20000:
            raise ValueError("payload too large")
        return v
