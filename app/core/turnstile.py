"""Cloudflare Turnstile verification for bot protection."""

import logging
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _expected_hosts() -> set[str]:
    """Hostnames a token may come from.

    Uses MOVIEHUB_TURNSTILE_HOSTNAME verbatim when set (no URL parsing, no quote
    stripping). Otherwise derives it from MOVIEHUB_APP_BASE_URL. Production trusts
    only that host; non-production also accepts loopback. The request Host header is
    never consulted: it is attacker-controlled.
    """
    settings = get_settings()
    if settings.turnstile_hostname:
        hosts = {settings.turnstile_hostname.lower()}
    else:
        base = settings.app_base_url
        host = (urlparse(base).hostname or "").lower()
        hosts = {host} if host else set()
    if settings.environment != "production":
        hosts |= _LOOPBACK
    return hosts


async def verify_turnstile(token: str, action: str, remote_ip: str | None = None) -> bool:
    """Verify a Turnstile token against success, action, and hostname.

    Skipped (returns True) when no secret is configured. Fails closed on any network
    or parse error.
    """
    settings = get_settings()
    if not settings.turnstile_secret_key:
        return True

    if not token or len(token) > 2048:
        logger.warning("Turnstile token missing or oversized (len=%d)", len(token) if token else 0)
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

    success = result.get("success")
    returned_action = result.get("action")
    returned_hostname = (result.get("hostname") or "").lower()
    expected_hosts = _expected_hosts()

    if not success:
        logger.warning("Turnstile rejected: errors=%s", result.get("error-codes", []))
        return False
    if returned_action != action:
        logger.warning("Turnstile action mismatch: got %r, want %r", returned_action, action)
        return False
    if returned_hostname not in expected_hosts:
        logger.warning("Turnstile hostname mismatch: got %r, expected one of %s", returned_hostname, expected_hosts)
        return False

    logger.info("Turnstile verified: action=%s hostname=%s", returned_action, returned_hostname)
    return True
