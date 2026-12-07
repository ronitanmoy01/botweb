"""WebSocket authentication: validate session, Origin, and account status.

The session cookie is shared with HTTP. Starlette's SessionMiddleware signs the
cookie with a plain TimestampSigner (no salt) over base64-encoded JSON, and
WebSocket scopes DO pass through that middleware, so the decoded session is
already on the scope. We read it from there rather than re-decoding the cookie.
Identity is never taken from client JSON.
"""

import logging
import uuid
from urllib.parse import urlparse

from fastapi import WebSocket
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.dependencies.auth import SESSION_USER_KEY
from app.models.user import User

logger = logging.getLogger(__name__)


def _same_origin(origin: str | None, expected: str) -> bool:
    """Compare scheme and authority, so a different scheme or port is rejected."""
    if not origin:
        return False
    a, b = urlparse(origin), urlparse(expected)
    return (a.scheme, a.netloc) == (b.scheme, b.netloc)


def _origin_allowed(origin: str | None, websocket: WebSocket) -> bool:
    """Same-origin check that survives local testing and proxies.

    A browser WebSocket always sends the page's Origin, so a hostile page sends
    its own origin and the Host header is ours. Accept when Origin matches the
    configured base URL (email links / canonical host) OR the request's own Host
    header (localhost, 127.0.0.1, LAN IP, proxy). Both are same-origin for the
    browser that opened the socket; a cross-site page fails both.
    """
    if not origin:
        return False
    if _same_origin(origin, get_settings().app_base_url):
        return True
    host = websocket.headers.get("host")
    return bool(host) and _same_origin(origin, f"{urlparse(origin).scheme}://{host}")


async def authenticate_websocket(websocket: WebSocket) -> tuple[User | None, AsyncSession | None, str]:
    """Validate Origin and the session-decoded user, return (user, session, error).

    If user is None, the caller must close the socket with the error. The caller
    owns the returned session and must close it after the socket ends.
    """
    origin = websocket.headers.get("origin")
    if not _origin_allowed(origin, websocket):
        return None, None, "Invalid origin."

    session_data = websocket.scope.get("session")
    user_id_str = session_data.get(SESSION_USER_KEY) if session_data else None
    if not user_id_str:
        return None, None, "Authentication required."

    session = SessionLocal()
    try:
        user = await session.get(User, uuid.UUID(user_id_str))
        if user is None or not user.is_active:
            await session.close()
            return None, None, "Account inactive or not found."
        return user, session, ""
    except Exception:  # noqa: BLE001 - never leak a DB error to the client
        logger.exception("WebSocket auth lookup failed")
        await session.close()
        return None, None, "Authentication error."


__all__ = ["authenticate_websocket"]
