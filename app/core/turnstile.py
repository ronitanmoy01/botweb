"""Cloudflare Turnstile verification for bot protection."""

import logging
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def _expected_hosts() -> set[str]:
    """Hostnames a token may come from. Production accepts only APP_BASE_URL's host."""
    settings = get_settings()
    host = urlparse(settings.app_base_url).hostname or ""
    hosts = {host} if host else set()
    if settings.environment != "production":
        hosts |= {"localhost", "127.0.0.1"}
    return hosts


async def verify_turnstile(token: str, action: str, remote_ip: str | None = None) -> bool:
    """Verify a Turnstile token against success, action, and hostname.

    Skipped (returns True) when no secret is configured, so local/dev setups without
    keys still work. Fails closed on any network or parse error.
    """
    settings = get_settings()
    if not settings.turnstile_secret_key:
        return True

    if not token or len(token) > 2048:
        logger.warning("Turnstile token missing or oversized")
        return False

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                _SITEVERIFY,
                data={
                    "secret": settings.turnstile_secret_key,
                    "response": token,
                    "remoteip": remote_ip or "",
                },
            )
            result = resp.json()
    except (httpx.TimeoutException, httpx.RequestError, ValueError) as exc:
        logger.error("Turnstile verification error: %s", exc)
        return False

    if not result.get("success"):
        logger.warning("Turnstile rejected: %s", result.get("error-codes", []))
        return False
    if result.get("action") != action:
        logger.warning("Turnstile action mismatch: got %r, want %r", result.get("action"), action)
        return False
    if result.get("hostname") not in _expected_hosts():
        logger.warning("Turnstile hostname mismatch: %r", result.get("hostname"))
        return False
    return True
