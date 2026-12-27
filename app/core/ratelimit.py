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

Admin-editable policies
-----------------------
Every endpoint budget is registered here under its scope name with the value
declared on the decorator as the default. ``set_policies()`` replaces the live
values, which is how the System settings page makes a limit editable without a
restart; ``site_settings.apply_live()`` calls it at startup and on save.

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

import re
import time
from typing import Any, Callable

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.routing import iter_route_contexts
from limits import parse_many
from slowapi import Limiter
from slowapi.middleware import _should_exempt, sync_check_limits
from slowapi.wrappers import Limit, LimitGroup
from starlette.datastructures import MutableHeaders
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

# The live fallback limit; the admin panel can replace it without a restart.
_default_value = _settings.rate_limit_default.strip()

limiter = Limiter(
    key_func=auth_or_ip,
    default_limits=[] if _default_value == "" else [_default_value],
    application_limits=[],
    headers_enabled=True,
    strategy=_settings.rate_limit_strategy,
    storage_uri=_settings.rate_limit_storage_uri,
    auto_check=True,
    enabled=_settings.rate_limit_enabled,
    retry_after="delta-seconds",
)


_MESSAGE = "Too many requests."
_RETRY_SUFFIX = re.compile(r"\s*(Try again (later|shortly)|Slow down a little)\.?\s*$", re.IGNORECASE)


def _wait_phrase(seconds: int) -> str:
    """Human duration: '45 seconds', '3 minutes', '2 hours', '1 day'."""
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = (seconds + 59) // 60
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = (minutes + 59) // 60
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    days = (hours + 23) // 24
    return f"{days} day{'s' if days != 1 else ''}"


def _wait_seconds(limit: Any) -> int | None:
    """Seconds until the failing bucket resets, or None if the backend cannot say."""
    if not limit:
        return None
    try:
        reset_epoch, _ = limiter.limiter.get_window_stats(limit[0], *limit[1])
    except Exception:  # noqa: BLE001 - a stats failure must not turn 429 into 500
        return None
    return max(0, int(reset_epoch - time.time()) + 1)


def rate_limit_exceeded(request: Request, exc: Any) -> Response:
    """Friendly, consistent 429 response with Retry-After.

    slowapi attaches the failing limit to ``request.state.view_rate_limit``.
    We mirror its header injection (X-RateLimit-*) and add Retry-After in
    seconds so clients know when they may retry. Never leaks internals.

    The message always says how long to wait ("Try again in 3 minutes.") so a
    member knows whether to retry now or come back later.

    Browsers get the rendered page (they ask for ``text/html``), JSON clients
    and the ``/api/`` routes get a JSON body, matching how the app already
    answers pages versus API calls.
    """
    limit = getattr(request.state, "view_rate_limit", None)
    custom = getattr(getattr(exc, "limit", None), "error_message", None)
    message = custom if isinstance(custom, str) and custom else _MESSAGE
    # Drop a policy's vague "Try again later." and state the actual wait instead.
    message = _RETRY_SUFFIX.sub("", message).strip()
    wait = _wait_seconds(limit)
    message = f"{message} Try again in {_wait_phrase(wait) if wait is not None else 'a moment'}."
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

# scope -> limit string declared on the decorators. The admin panel edits these
# live; the declared value is the default shown when nothing is stored.
_POLICY_DEFAULTS: dict[str, str] = {}
_policy_values: dict[str, str] = {}
# The limits exactly as the decorators declared them, captured before the first
# edit so a reset can restore them (rebuilding from the live table would keep
# the edited value).
_DECLARED: dict[str, list[Limit]] | None = None

# How the settings page lists the policies: (group heading, [(scope, label)]).
POLICY_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Accounts", [
        ("login", "Sign-in attempts (per IP)"),
        ("login_account", "Sign-in attempts (per account)"),
        ("register", "Registrations (per IP)"),
        ("logout", "Sign-out"),
        ("forgot_password", "Password reset requests (per IP)"),
        ("forgot_password_account", "Password reset requests (per account)"),
        ("reset_password", "Password changes (per IP)"),
        ("reset_password_account", "Password changes (per account)"),
        ("email_verify", "Email verification (per IP)"),
        ("email_verify_user", "Email verification (per user)"),
        ("resend_verification", "Resend verification email"),
        ("profile_name", "Display-name changes"),
        ("profile_avatar", "Avatar changes"),
        ("privacy_update", "Privacy setting changes"),
    ]),
    ("Messages", [
        ("message_send", "Send a message"),
        ("message_edit", "Edit a message"),
        ("message_delete", "Delete a message"),
        ("message_reactions", "Message reactions"),
        ("message_search", "Message search"),
        ("message_mute", "Mute a conversation"),
        ("message_typing", "Typing indicator"),
        ("message_read", "Read receipts"),
        ("message_presence", "Presence heartbeat"),
        ("message_sync", "History sync"),
    ]),
    ("Community", [
        ("comment_submit", "Post a comment"),
        ("comment_edit", "Edit a comment"),
        ("comment_delete", "Delete a comment"),
        ("review_submit", "Post a review"),
        ("rating_delete", "Remove a rating"),
        ("favorite_toggle", "Favourite toggle"),
        ("watchlist_toggle", "Watchlist toggle"),
        ("report_user", "Report a user"),
        ("friend_send", "Friend requests sent"),
        ("friend_accept", "Friend requests accepted"),
        ("friend_reject", "Friend requests rejected"),
        ("friend_cancel", "Friend requests cancelled"),
        ("friend_remove", "Friend removals"),
        ("friend_block", "Block a user"),
        ("friend_unblock", "Unblock a user"),
        ("invite_create", "Create an invitation"),
        ("invite_revoke", "Revoke an invitation"),
        ("contribute_submit", "Submit a title"),
        ("suggest_link", "Suggest a vault link"),
        ("public_profile", "Public profile views"),
        ("notifications_unread", "Unread badge"),
        ("notifications_read", "Mark notification read"),
        ("notifications_read_all", "Mark all notifications read"),
    ]),
    ("Public pages", [
        ("movie_detail", "Movie page"),
        ("series_detail", "Series page"),
        ("person_detail", "Person page"),
        ("search", "Search (per IP)"),
        ("search_user", "Search (per user)"),
    ]),
]


def policy_defaults() -> dict[str, str]:
    """Every editable policy scope with the value declared on its decorator."""
    return dict(_POLICY_DEFAULTS)


def policy_value(scope: str) -> str:
    """The live value for one policy (stored override, else the declared default)."""
    return _policy_values.get(scope, _POLICY_DEFAULTS.get(scope, ""))


def is_valid(value: str) -> bool:
    """True when `value` parses as a slowapi limit string."""
    try:
        parse_many(value)
    except ValueError:
        return False
    return True


def _rebuild_limits() -> None:
    """Re-parse the registered route limits from the live policy values.

    slowapi parses a decorator's limit string once, at import, into
    ``_route_limits``; replacing an entry is how a limit changes without a
    restart. The first call snapshots the declared limits so later rebuilds
    always start from the decorator values, not the last edited ones — a reset
    (or dropping an override) therefore restores the declared budget.
    """
    global _DECLARED
    if _DECLARED is None:
        _DECLARED = {name: list(limits) for name, limits in limiter._route_limits.items()}
    for name, limits in _DECLARED.items():
        grouped: dict[str, list[Limit]] = {}
        order: list[str] = []
        for lim in limits:
            scope = lim.scope
            if scope not in grouped:
                grouped[scope] = []
                order.append(scope)
            grouped[scope].append(lim)
        rebuilt: list[Limit] = []
        for scope in order:
            originals = grouped[scope]
            raw = _policy_values.get(scope) if scope in _POLICY_DEFAULTS else None
            if raw is None or not is_valid(raw):
                rebuilt.extend(originals)
                continue
            proto = originals[0]
            for item in parse_many(raw):
                rebuilt.append(
                    Limit(
                        item, proto.key_func, scope, proto.per_method, proto.methods,
                        proto.error_message, proto.exempt_when, proto.cost, proto.override_defaults,
                    )
                )
        limiter._route_limits[name] = rebuilt


def set_policies(values: dict[str, str]) -> None:
    """Apply stored policy overrides and rebuild the registered limits.

    Unknown scopes and unparseable strings are skipped, so a bad row can never
    take the app down or leave a route unlimited.
    """
    for scope, raw in values.items():
        if scope not in _POLICY_DEFAULTS or not is_valid(raw):
            continue
        _policy_values[scope] = raw
    _rebuild_limits()


def default_limit() -> str:
    """The live fallback limit for routes without their own policy ("" = none)."""
    return _default_value


def reset_policies() -> None:
    """Drop every stored override, restoring the declared decorator defaults (tests)."""
    _policy_values.clear()
    _rebuild_limits()
    set_default_limit(_settings.rate_limit_default)


def set_default_limit(raw: str) -> None:
    """Replace the fallback limit. An empty string removes it."""
    global _default_value
    if raw.strip() and not is_valid(raw):
        return
    _default_value = raw.strip()
    limiter._default_limits = (
        [] if not _default_value
        else [LimitGroup(_default_value, limiter._key_func, None, False, None, None, None, 1, False)]
    )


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

    A scoped limit is also registered as an admin-editable policy: the value
    passed here is the default the settings page shows until one is saved.
    """
    if scope:
        _POLICY_DEFAULTS.setdefault(scope, limit_value)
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


class RouteAwareSlowAPIMiddleware:
    """Rate limit middleware that also covers routes on included APIRouters.

    Pure ASGI, not BaseHTTPMiddleware: a client disconnect then never runs the
    request inside a middleware cancel scope that cancels in-flight DB cleanup.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> Any:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        app = scope["app"]
        lim_ = app.state.limiter
        if not lim_.enabled:
            return await self.app(scope, receive, send)
        handler = _route_handler(app, scope)
        if _should_exempt(lim_, handler):
            return await self.app(scope, receive, send)
        request = Request(scope, receive=receive, send=send)
        error_response, should_inject_headers = sync_check_limits(lim_, request, handler, app)
        if error_response is not None:
            return await error_response(scope, receive, send)
        if not should_inject_headers:
            return await self.app(scope, receive, send)

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                lim_._inject_asgi_headers(MutableHeaders(scope=message), request.state.view_rate_limit)
            await send(message)

        return await self.app(scope, receive, send_with_headers)