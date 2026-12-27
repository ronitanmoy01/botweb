import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.core.config import APP_DIR, BASE_DIR, get_settings
from app.core.ratelimit import RouteAwareSlowAPIMiddleware, limiter, rate_limit_exceeded
from app.core.templating import templates
from app.dependencies.auth import get_current_user
from app.routers import health, seo
from app.routers.admin import analytics as admin_analytics, applications as admin_applications, audit as admin_audit, contributions as admin_contributions, dashboard, mail_log, moderation, movies as admin_movies, series as admin_series, settings as admin_settings, social_moderation, system as admin_system, taxonomies as admin_taxonomies, users as admin_users, vault as admin_vault
from app.routers.auth import accounts, email_verification, password_reset, profile
from app.routers.community import leaderboard, members, messages, notifications, public_profile, social_friends, social_settings
from app.routers.community import api_messages, events
from app.routers.member import community as member_community, features as member_features, points as member_points, social as member_social
from app.routers.public import catalog, home, person
from app.services import email_worker

SESSION_MAX_AGE_SECONDS = 14 * 24 * 60 * 60
PRUNE_INTERVAL_SECONDS = 3600
logger = logging.getLogger(__name__)


# Templates use inline <script>/<style>/onclick and the Tailwind + htmx CDNs, so script and style need 'unsafe-inline'.
_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://unpkg.com https://challenges.cloudflare.com; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; media-src 'self' https:; "
    "connect-src 'self' https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


class SecurityHeadersMiddleware:
    """Pure ASGI so a client disconnect cannot cancel downstream DB cleanup.

    The old @app.middleware("http") used BaseHTTPMiddleware, whose cancel scope
    cancelled asyncpg termination and logged "Exception terminating connection".
    """

    def __init__(self, app: Any, *, production: bool) -> None:
        self.app = app
        self.production = production

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Content-Security-Policy", _CSP)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                if self.production:
                    headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            await send(message)

        return await self.app(scope, receive, send_with_headers)


def create_app() -> FastAPI:
    settings = get_settings()
    hide_api_docs = settings.environment == "production"  # the schema maps every admin route, so keep it off in prod

    _email_worker_stop: asyncio.Event | None = None
    _email_worker_task: asyncio.Task | None = None
    _prune_stop: asyncio.Event | None = None
    _prune_task: asyncio.Task | None = None

    async def _prune_events_loop(stop: asyncio.Event) -> None:
        """Drop SSE events past the retention window once an hour."""
        from app.core.database import SessionLocal
        from app.core.events import prune_events

        while not stop.is_set():
            try:
                async with SessionLocal() as session:
                    await prune_events(session)
            except Exception:  # noqa: BLE001 - a prune failure must not take the app down
                logger.exception("SSE event prune failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=PRUNE_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        """Start/stop the email worker and SSE prune task. Never crashes the app if SMTP is misconfigured."""
        nonlocal _email_worker_stop, _email_worker_task, _prune_stop, _prune_task
        # Apply the admin's saved settings before anything reads the config, so a
        # change from the settings page survives a restart.
        from app.core.database import SessionLocal
        from app.services import site_settings as _site_settings

        try:
            async with SessionLocal() as session:
                await _site_settings.apply_stored(session, settings)
        except Exception:  # noqa: BLE001 - a missing table on first boot must not stop the app
            logger.warning("Could not load saved site settings; using .env values.")
        # Independent of SMTP: the SSE outbox must not grow forever.
        _prune_stop = asyncio.Event()
        _prune_task = asyncio.create_task(_prune_events_loop(_prune_stop))

        if not email_worker.worker_available():
            if settings.mail_enabled and not settings.email_configured:
                logger.warning("Email is enabled but SMTP is not fully configured; the worker will not start.")
        else:
            _email_worker_stop = asyncio.Event()
            _email_worker_task = asyncio.create_task(email_worker.worker_loop(_email_worker_stop))
            logger.info("Email worker started")

        yield

        if _prune_stop is not None:
            _prune_stop.set()
        if _prune_task is not None:
            try:
                await asyncio.wait_for(_prune_task, timeout=30)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001 - shutdown must not hang
                _prune_task.cancel()
        if _email_worker_stop is not None:
            _email_worker_stop.set()
        if _email_worker_task is not None:
            try:
                await asyncio.wait_for(_email_worker_task, timeout=30)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001 - shutdown must not hang
                _email_worker_task.cancel()

    app = FastAPI(
        title=settings.site_name,
        docs_url=None if hide_api_docs else "/docs",
        openapi_url=None if hide_api_docs else "/openapi.json",
        redoc_url=None,
        dependencies=[Depends(get_current_user)],  # resolves the user once per request for the header
        lifespan=lifespan,
    )

    # General default limit for routes without their own decorator. Added before
    # SessionMiddleware so it runs after it and can key on the signed-in user;
    # static assets and decorated routes are skipped by slowapi itself.
    app.add_middleware(RouteAwareSlowAPIMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        same_site="lax",
        https_only=settings.environment == "production",
        max_age=SESSION_MAX_AGE_SECONDS,
    )
    # HTML pages are tens of KB; gzip cuts first byte on every navigation.
    # text/event-stream, images, fonts and video are excluded by Starlette's defaults.
    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(SecurityHeadersMiddleware, production=settings.environment == "production")

    app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
    app.include_router(home.router)
    app.include_router(catalog.router)
    app.include_router(person.router)
    app.include_router(seo.router)
    app.include_router(health.router)
    app.include_router(accounts.router)
    app.include_router(profile.router)
    app.include_router(password_reset.router)
    app.include_router(email_verification.router)
    app.include_router(member_community.router)
    app.include_router(member_features.router)
    app.include_router(member_points.router)
    app.include_router(member_social.router)
    app.include_router(leaderboard.router)
    app.include_router(public_profile.router)
    app.include_router(members.router)
    app.include_router(social_friends.router)
    app.include_router(messages.router)
    app.include_router(social_settings.router)
    app.include_router(notifications.router)
    app.include_router(events.router)
    app.include_router(api_messages.router)
    app.include_router(admin_settings.router)
    app.include_router(mail_log.router)
    app.include_router(admin_applications.router)
    app.include_router(admin_contributions.router)
    app.include_router(admin_vault.router)
    app.include_router(dashboard.router)
    app.include_router(admin_movies.router)
    app.include_router(admin_series.router)
    app.include_router(admin_taxonomies.router)
    app.include_router(moderation.router)
    app.include_router(admin_users.router)
    app.include_router(admin_audit.router)
    app.include_router(admin_analytics.router)
    app.include_router(social_moderation.router)
    app.include_router(admin_system.router)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        return templates.TemplateResponse(request, "errors/404.html", {"page_title": "Not found"}, status_code=404)

    # Rate limiting: the decorators raise RateLimitExceeded; this turns it into a
    # friendly 429 with Retry-After before it can bubble up as an internal error.
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded)

    return app


app = create_app()
