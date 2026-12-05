"""Cloudflare Turnstile verification for bot protection."""

import httpx
from app.core.config import get_settings


async def verify_turnstile(token: str, remote_ip: str | None = None) -> bool:
    """Verify a Turnstile response token. Returns True if valid, False otherwise.

    When TURNSTILE_SECRET_KEY is unset, verification is skipped and returns True
    (no bot protection). Set the secret to enable enforcement.
    """
    settings = get_settings()
    if not settings.turnstile_secret_key:
        return True  # secret not configured, skip verification

    if not token or len(token) > 2048:
        return False

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={
                    "secret": settings.turnstile_secret_key,
                    "response": token,
                    "remoteip": remote_ip or "",
                },
            )
            result = resp.json()
            return result.get("success") is True
    except (httpx.TimeoutException, httpx.RequestError, ValueError, KeyError):
        # network/parse failure = reject (fail closed)
        return False
