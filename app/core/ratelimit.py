"""Centralized rate limiting for MovieHub using slowapi.

One :class:`Limiter` instance serves the whole app — routers import ``limiter``
from here and never construct their own. Endpoint policies (the limits, scopes
and key strategies for every protected route) are declared at each route with
:func:`limit` so the policy reads in place.

Identity and proxies
--------------------
The key functions never trust ``X-Forwarded-For`` / ``X-Real-IP`` blindly.
``client_ip()`` only reads those headers when the immediate socket peer is one
of the configured trusted proxies (``MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES``);
otherwise the client's address is the peer itself, so a caller cannot spoof a
new identity to dodge a per-IP limit.

Authenticated endpoints key on the session's signed-in user id (read from
``request.session``, which the limiter's key function can reach synchronously
without a database hit). When no user is signed in, they fall back to the
client IP, so anonymous abuse is still capped.

429 responses
-------------
``rate_limit_exceeded()`` renders a friendly, consistent ``429`` with a
``Retry-After`` header (seconds until the bucket resets) when the storage can
compute one. It follows the app's existing conventions: JSON bodies, no
internal details, no stack traces.

Storage
-------
Default is ``memory://`` — process-local and reset on restart, which is fine
for the current single-instance deployment. Set
``MOVIEHUB_RATE_LIMIT_STORAGE_URI`` to a shared ``redis://`` URL (or any
backend ``limits`` supports) when running multiple workers/instances; no code
changes are needed — the limiter is constructed from settings at import time.

Tests
-----
``Limiter.reset()`` clears the current in-memory storage, so the test fixture
calls it before each test to get an isolated, deterministic window.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.routing import iter_route_contexts
from limits import parse_many
from slowapi import Limiter
from slowapi.middleware import SlowAPIMiddleware, _should_exempt, sync_check_limits
from starlette.responses import Response
from starlette.routing import Match

from app.core.config import get_settings


def client_ip(request: Request) -> str:
    """Best-effort client IP, honoring forwarded headers only from trusted proxies.

    See the module docstring. Returns a safe placeholder when the peer is
    unknown so key functions never crash on a malformed request.
    """
    settings = get_settings()
    peer = request.client.host if request.client else ""
    trusted = {
        p.strip() for p in settings.rate_limit_trusted_proxies.split(",") if p.strip()
    }
    if peer and peer in trusted:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            # Our proxy appends the client; the left-most entry is the original.
            return forwarded.split(",")[0].strip() or peer
        real_ip = request.headers.get("x-real-ip", "")
        if real_ip:
            return real_ip.strip() or peer
    # Untrusted peer (or no peer info): the socket address is the identity.
    return peer or "unknown"


def _session_user_id(request: Request) -> str | None:
    """Signed-in user id from the session, or ``None`` for anonymous requests."""
    session = getattr(request, "session", None)
    if not session:
        return None
    uid = session.get("user_id")
    return str(uid) if uid else None


def per_ip(request: Request) -> str:
    """Key: the client IP only."""
    return f"ip:{client_ip(request)}"


def auth_or_ip(request: Request) -> str:
    """Key: the signed-in user id when authenticated, else the client IP.

    This is the workhorse key for endpoints both members and guests can hit —
    authenticated identity gets its own budget, anonymous traffic shares the
    per-IP budget.
    """
    uid = _session_user_id(request)
    return f"user:{uid}" if uid else per_ip(request)


def auth_only(request: Request) -> str:
    """Key: the signed-in user id. Anonymous requests share one anonymous bucket."""
    uid = _session_user_id(request)
    return f"user:{uid}" if uid else "user:anonymous"


def _form_email(request: Request) -> str:
    """The submitted ``email`` form field, lowercased, or ``""`` when absent."""
    form = getattr(request, "_form", None)
    try:
        return str(form.get("email", "")).strip().lower() if form is not None else ""
    except Exception:  # noqa: BLE001 - a malformed body must not break the request
        return ""


def account(request: Request) -> str:
    """Key: the email submitted with the form.

    Stack with ``per_ip`` and ``exempt_when=no_account`` so the account bucket
    only exists for requests that actually name an account. An empty key makes
    slowapi skip the limit and log an error, which the exemption avoids.
    """
    email = _form_email(request)
    return f"account:{email}" if email else ""


def signed_in(request: Request) -> str:
    """Key: the signed-in user id.

    Stack with ``per_ip`` and ``exempt_when=anonymous`` for "IP + user"
    coverage: anonymous traffic is capped once per IP, signed-in traffic per
    IP *and* per user, with no double-counting of the same request.
    """
    uid = _session_user_id(request)
    return f"user:{uid}" if uid else ""


def anonymous(request: Request) -> bool:
    """Exemption for user-scoped limits: no signed-in user, nothing to key on."""
    return _session_user_id(request) is None


def no_account(request: Request) -> bool:
    """Exemption for account-scoped limits: no email submitted, nothing to key on."""
    return not _form_email(request)


# The one limiter for the whole app. Constructed from settings so the storage,
# strategy and on/off switch are all configurable via environment.
# ``key_func`` is the fallback used by the default (general) limit: authenticated
# users get their own budget, anonymous traffic shares the per-IP one.
_settings = get_settings()
# Validate the env-supplied default at import time: slowapi parses default limits
# lazily, so a typo would otherwise boot fine and fail on the first request.
if _settings.rate_limit_default.strip():
    parse_many(_settings.rate_limit_default)

limiter = Limiter(
    key_func=auth_or_ip,
    default_limits=[] if _settings.rate_limit_default.strip() == "" else [_settings.rate_limit_default],
    application_limits=[],
    headers_enabled=True,
    strategy=_settings.rate_limit_strategy,
    storage_uri=_settings.rate_limit_storage_uri,
    auto_check=True,
    enabled=_settings.rate_limit_enabled,
    retry_after="delta-seconds",
)


_MESSAGE = "Too many requests. Please slow down and try again in a moment."


def rate_limit_exceeded(request: Request, exc: Any) -> Response:
    """Friendly, consistent 429 response with Retry-After.

    slowapi attaches the failing limit to ``request.state.view_rate_limit``.
    We mirror its header injection (X-RateLimit-*) and add Retry-After in
    seconds so clients know when they may retry. Never leaks internals.

    Browsers get the rendered page (they ask for ``text/html``), JSON clients
    and the ``/api/`` routes get a JSON body, matching how the app already
    answers pages versus API calls.
    """
    limit = getattr(request.state, "view_rate_limit", None)
    custom = getattr(getattr(exc, "limit", None), "error_message", None)
    message = custom if isinstance(custom, str) and custom else _MESSAGE
    wants_html = "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/api/")
    if wants_html:
        from app.core.templating import templates

        response: Response = templates.TemplateResponse(
            request,
            "errors/429.html",
            {"page_title": "Too many requests", "message": message},
            status_code=429,
        )
    else:
        response = JSONResponse({"error": message}, status_code=429)
    # Reuse slowapi's header injection so X-RateLimit-* and Retry-After are set
    # exactly as the library would (it understands the memory & redis backends).
    limiter._inject_headers(response, limit)
    return response


# -- policy helpers -----------------------------------------------------------

def limit(
    limit_value: str,
    key_func: Callable[[Request], str] = auth_or_ip,
    *,
    scope: str | None = None,
    error_message: str | None = None,
    exempt_when: Callable[[Request], bool] | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Apply a rate limit.

    ``scope`` groups multiple endpoints into one shared budget (e.g. the
    server-rendered send route and the JSON API send route share the message
    budget). When ``scope`` is None the budget is per-endpoint.

    ``exempt_when`` skips the limit for requests the key function cannot
    identify (e.g. ``anonymous`` for a user-scoped limit), so stacked
    "IP + user" policies do not double-count anonymous traffic.
    """
    if scope:
        return limiter.shared_limit(
            limit_value,
            scope,
            key_func=key_func,
            error_message=error_message,
            exempt_when=exempt_when,
        )
    return limiter.limit(
        limit_value,
        key_func=key_func,
        error_message=error_message,
        exempt_when=exempt_when,
    )


def exempt(func: Callable) -> Callable:
    """Exempt a route from rate limiting entirely (e.g. the SSE stream)."""
    return limiter.exempt(func)


# -- general default limit middleware -----------------------------------------

def _routes_with_endpoints(app: Any) -> list[tuple[Any, Callable]]:
    """Resolve included routers to their real routes once per app (the table is fixed after startup)."""
    cached = getattr(app.state, "_rl_routes", None)
    if cached is None:
        cached = [
            (ctx.original_route, ctx.original_route.endpoint)
            for ctx in iter_route_contexts(app.routes)
            if getattr(ctx.original_route, "endpoint", None) is not None
        ]
        app.state._rl_routes = cached
    return cached


def _route_handler(app: Any, scope: Any) -> Callable | None:
    """Return the endpoint for the matched route, unwrapping FastAPI included routers.

    slowapi's middleware walks ``app.routes`` looking for ``.endpoint``. FastAPI
    0.162 lists included routers as lazy ``_IncludedRouter`` objects that lack
    ``.endpoint``, so undecorated routes would silently miss the default limit.
    ``iter_route_contexts`` resolves them to the original routes.
    """
    for route, endpoint in _routes_with_endpoints(app):
        try:
            match, _ = route.matches(scope)
        except Exception:  # malformed scope: skip the route, never crash a request
            continue
        if match == Match.FULL:
            return endpoint
    return None


class RouteAwareSlowAPIMiddleware(SlowAPIMiddleware):
    """SlowAPI middleware that also covers routes on included APIRouters."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        app = request.app
        lim_ = app.state.limiter
        if not lim_.enabled:
            return await call_next(request)
        handler = _route_handler(app, request.scope)
        if _should_exempt(lim_, handler):
            return await call_next(request)
        error_response, should_inject_headers = sync_check_limits(lim_, request, handler, app)
        if error_response is not None:
            return error_response
        response = await call_next(request)
        if should_inject_headers:
            response = lim_._inject_headers(response, request.state.view_rate_limit)
        return response