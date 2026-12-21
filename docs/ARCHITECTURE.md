# MovieHub Architecture

**Last updated:** December 2026

## Stack

- Python 3.12, FastAPI, Starlette, Uvicorn, Pydantic v2 and pydantic-settings
- SQLAlchemy 2.x async sessions (`asyncpg` for PostgreSQL, `aiosqlite` for SQLite fallback), Alembic
- Jinja2 server-rendered HTML, HTMX for partial updates, Tailwind CSS CDN
- pwdlib (Argon2id) and itsdangerous for auth
- aiosmtplib for async SMTP, background email worker
- curl-cffi for IMDb scraping (sync, wrapped in `asyncio.to_thread`)
- slowapi (over `limits`) for per-route rate limiting
- pytest with FastAPI `TestClient` (httpx transport), 301 tests (26 SSE + 26 social + 30 rate-limit)
- Dependency management: uv

No Node, React, Django, or separate frontend build.

## Layout

```
app/
  main.py                     App factory, middleware, router registration, lifespan tasks
  cli.py                      `moviehub` console entry (serve, --migrate)
  version.py                  __version__
  alembic.ini                 Alembic config (script_location = %(here)s/migrations)
  core/
    config.py                 Settings (MOVIEHUB_* env), secret validation, zoneinfo timezone
    database.py               Async engine, SessionLocal, get_session dependency, Base
    templating.py             Jinja2 instance, filters, globals, meta_description helper
    security.py               Argon2 hasher, password_problem, login lockout, CSRF
    ratelimit.py              Single slowapi Limiter, key functions, 429 handler, route-aware middleware
    events.py                 EventDispatcher protocol, InMemoryDispatcher, publish_event(), format_sse(), prune_events()
    turnstile.py              Cloudflare Turnstile server-side verification
  models/
    user.py                   User, Role enum, ADMIN_ROLES constant
    catalog.py                Movie, Series, Season, Episode, Genre, Category, Language, Country, Review, Comment, Favorite, Watchlist
    community.py              PointsLedger, Invitation, RegistrationApplication, Contribution, PointsReason enum
    vault.py                  VaultLink, VaultStatus enum
    email.py                  EmailOutbox, EmailStatus enum
    tokens.py                 PasswordResetToken, EmailVerificationToken
    redirect.py               SlugRedirect
    analytics.py              View
    audit.py                  AuditLog
    site_settings.py          SiteSetting
    friends.py                FriendRequest, Friendship, UserBlock, UserPresence
    messaging.py              Conversation, ConversationMember, Message, MessageDeletion, Notification, MessageReport, UserReport
    messages.py               MessageReaction, MessageEvent (outbox + SSE event-ID namespace)
  services/
    admin_log.py              log_action(session, actor, action, target, detail)
    analytics.py              is_bot(), record_view()
    avatar_service.py         validate_avatar_url(), get_gravatar_url(), get_dicebear_url(), get_default_avatar()
    email.py                  render_email(), send_message(), enqueue_email()
    email_worker.py           worker_loop() background task, drain_once()
    friends.py                send_request(), accept_request(), reject_request(), cancel_request(), remove_friend(), status_between()
    invitations.py            new_invite_code(), pay_pending_invite_rewards()
    media.py                  image_url(), slugify(), unique_slug()
    messaging.py              get_or_create_conversation(), send_message(), load_history(), mark_read(), mute/unmute(), delete_for_me(), search_messages(), edit_message(), delete_message(), toggle_reaction(), message_payload()
    notifications.py          create_notification(), unread_count(), mark_read(), mark_all_read()
    points.py                 credit(), charge(), reserve(), release(), can_invite(), level_for()
    presence.py               In-process presence registry + DB last_seen persistence + is_online_live() (90s TTL)
    reports.py                create/review/dismiss report, audit via admin_log
    reputation.py             Leaderboard and level helpers (current points_balance)
    site_settings.py          get_value(), set_value(), stored_overrides(), apply_live(), apply_stored()
    social_permissions.py     can_view_member(), is_blocked(), can_message(), privacy_of()
    system_info.py            Build/commit info for the admin System Information page
    tokens.py                 new_token(), consume_token()
    validation.py             valid_uuids()
    vault.py                  Vault link query helpers
  dependencies/
    auth.py                   get_current_user(), require_roles(), get_csrf_token(), check_csrf()
  routers/
    health.py                 GET /healthz (DB query, 503 on failure)
    seo.py                    GET /robots.txt, /sitemap.xml
    public/
      home.py                 GET / (featured content)
      catalog.py              GET /movies/, /series/, /search/
      person.py               GET /person/{slug}/
    auth/
      accounts.py             GET/POST /login/, /register/, /logout/
      email_verification.py   GET /verify-email/, POST /resend-verification/
      password_reset.py       GET/POST /forgot-password/, /reset-password/
      profile.py              GET /profile/, /edit-profile/, POST /change-name/, /profile/avatar/
    member/
      community.py            GET/POST /contribute/, /my/invites/, /my/favorites/, /my/watchlist/
      features.py             GET/POST /movie/{slug}/favorite/, /series/{slug}/watchlist/, etc.
      points.py               GET /points/ (ledger history)
      social.py               POST /movie/{slug}/review/, /series/{slug}/review/, rating delete
    community/
      leaderboard.py          GET /leaderboard/
      public_profile.py       GET /member/{name}/
      members.py              GET /members/ (paginated directory)
      social_friends.py       GET/POST /friends/, /friends/requests/, /friends/blocked/
      messages.py             GET/POST /messages/, /messages/{user_id}/
      social_settings.py      GET/POST /settings/privacy/
      notifications.py        GET/POST /notifications/
      events.py               GET /api/events/stream (SSE, one per tab)
      api_messages.py         POST /api/messages/* (JSON mutations + CSRF)
    admin/
      dashboard.py            GET /admin-panel/ (stats dashboard)
      settings.py             GET/POST /admin-panel/settings/ (unified system settings)
      mail_log.py             GET /admin-panel/email/log/
      movies.py               GET/POST /admin-panel/movies/ (CRUD, IMDb import)
      series.py               GET/POST /admin-panel/series/ (CRUD, seasons, episodes)
      taxonomies.py           GET/POST /admin-panel/taxonomies/ (genres, categories, languages, countries)
      users.py                GET/POST /admin-panel/users/ (role changes, activation, auto-approve toggle)
      applications.py         GET/POST /admin-panel/applications/ (new account approval queue)
      contributions.py        GET/POST /admin-panel/contributions/ (member submissions moderation)
      vault.py                GET/POST /admin-panel/vault/ (vault links moderation)
      moderation.py           GET/POST /admin-panel/moderation/ (reviews, comments)
      audit.py                GET /admin-panel/audit/ (audit log)
      analytics.py            GET /admin-panel/analytics/ (view counts)
      social_moderation.py    GET/POST /admin-panel/social/reports/ (reported messages and users)
      system.py               GET /admin-panel/system/ (version, build info, environment)
  scripts/
    create_admin.py           CLI: create super_admin user
    import_imdb.py            IMDb import CLI; save_title(), enrich_title()
    imdb_v2.py                Bundled IMDb GraphQL scraper (curl-cffi, sync)
    add_points.py             CLI: manual points adjustment
    seed_taxonomies.py        CLI: seed default genres/categories/languages/countries
  templates/
    base.html                 Shared layout (head, header, footer, flash messages, CSP meta)
    errors/404.html
    errors/429.html           Friendly 429 page rendered for browser requests hitting a limit
    public/                   home, movies_list, movie_detail, series_list, series_detail, search, person_detail, help, leaderboard, member_profile, taxonomy_list, exclusive, placeholder, _search_results
    auth/                     login, register, register_closed, application_pending, profile, edit_profile, forgot_password, reset_password, verification_pending, verification_done
    member/                   contribute, contributions, invites, invite_created, favorites, watchlist, points
    community/                members, friends, friend_requests, blocked_users, social_settings, settings_hub, notifications
    messaging/                inbox, conversation, search, partials/message_list
    admin/                    base, dashboard, settings, mail_log, movies_list, movie_form, series_list, series_form, taxonomies, users, applications, contributions, vault, vault_titles, vault_title, moderation, moderation_approved, audit, analytics, social_reports, system_info, partials/sidebar
    components/               header, footer, social, vault, form_errors
    macros/                   avatar.html (user_avatar macro)
    emails/                   base + email_verification, invitation, password_reset, password_changed, test_email (HTML + TXT)
  static/
    css/app.css               Two global overrides (smooth scroll, hide disclosure marker)
    js/chat.js                EventSource + fetch client
    images/imdb-link.png
  migrations/                 Alembic (async env, metadata = Base.metadata), 21 revisions
tests/                        conftest.py (temp DB, isolation), 25 test_*.py files (301 tests, 26 SSE, 30 rate-limit), _probe_social_routes.py
docs/                         This file, PRD.md, DATABASE_SCHEMA.md, DESIGN_SYSTEM.md, IMPLEMENTATION_PLAN.md, TESTING.md, DEPLOYMENT.md, PROJECT_COMPLETE.md
```

## Configuration

All settings via `MOVIEHUB_*` env vars, loaded by `pydantic-settings`. DB-persisted overrides in `site_settings` table hydrate the live `Settings` singleton at startup and on save.

| Variable | Default | Notes |
|---|---|---|
| `MOVIEHUB_ENVIRONMENT` | `development` | `development`, `test`, `production` |
| `MOVIEHUB_SECRET_KEY` | dev placeholder | Startup fails in `production` if unchanged |
| `MOVIEHUB_DATABASE_URL` | `sqlite+aiosqlite:///moviehub.db` | Use `postgresql+asyncpg://...` in production |
| `MOVIEHUB_SITE_NAME` | `MovieHub` | Overridable in `/admin-panel/settings/` |
| `MOVIEHUB_APP_BASE_URL` | `http://localhost:8000` | Base URL for email links (never derived from request Host header) |
| `MOVIEHUB_TIMEZONE` | `UTC` | Display timezone (IANA name, e.g. `Asia/Dhaka`; rendered via `zoneinfo`) |
| `MOVIEHUB_REGISTRATION_MODE` | `invite_only` | `invite_only` or `public` |
| `MOVIEHUB_REQUIRE_EMAIL_VERIFICATION` | `True` | Defer referral rewards until verified |
| `MOVIEHUB_POINTS_PER_VAULT_LINK` | `25` | Reward per approved vault link (IMDb links earn 0) |
| `MOVIEHUB_POINTS_PER_APPROVED_TITLE` | `50` | Reward when a submitted title is approved and published |
| `MOVIEHUB_POINTS_PER_INVITED_MEMBER` | `1000` | Cost to send invite |
| `MOVIEHUB_POINTS_PER_VERIFIED_REFERRAL` | `0` | Inviter bonus after the invitee verifies email |
| `MOVIEHUB_POINTS_PER_NAME_CHANGE` | `0` | Cost to change display name (0 = free) |
| `MOVIEHUB_INVITATION_EXPIRY_HOURS` | `72` | Invite link lifetime |
| `MOVIEHUB_MAIL_ENABLED` | `False` | Enable email sending |
| `MOVIEHUB_SMTP_HOST` | `smtp.gmail.com` | |
| `MOVIEHUB_SMTP_PORT` | `587` | |
| `MOVIEHUB_SMTP_USERNAME` | `""` | |
| `MOVIEHUB_SMTP_PASSWORD` | `""` | App password, not account password |
| `MOVIEHUB_SMTP_USE_TLS` | `True` | STARTTLS on port 587 |
| `MOVIEHUB_SMTP_USE_SSL` | `False` | True for port 465, False for STARTTLS 587 |
| `MOVIEHUB_SMTP_TIMEOUT` | `20` | Seconds |
| `MOVIEHUB_MAIL_FROM_ADDRESS` | `""` | Sender address; required before mail can send |
| `MOVIEHUB_MAIL_FROM_NAME` | `MovieHub` | |
| `MOVIEHUB_SUPPORT_EMAIL` | `""` | Help page contact link; falls back to `MAIL_FROM_ADDRESS` |
| `MOVIEHUB_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES` | `30` | Reset link lifetime |
| `MOVIEHUB_EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS` | `24` | Verification link lifetime |
| `MOVIEHUB_EMAIL_MAX_RETRIES` | `3` | Max delivery attempts per message |
| `MOVIEHUB_EMAIL_WORKER_INTERVAL_SECONDS` | `10` | Outbox poll interval |
| `MOVIEHUB_RESEND_VERIFICATION_COOLDOWN_SECONDS` | `60` | Throttle between verification emails |
| `MOVIEHUB_RATE_LIMIT_ENABLED` | `True` | Master switch for slowapi; tests set `false` |
| `MOVIEHUB_RATE_LIMIT_DEFAULT` | `120/minute` | Fallback limit for routes without their own policy; blank disables it |
| `MOVIEHUB_RATE_LIMIT_STORAGE_URI` | `memory://` | Process-local counter store; use `redis://…` across multiple workers |
| `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES` | `""` | Comma-separated proxy IPs whose `X-Forwarded-For` / `X-Real-IP` are trusted |
| `MOVIEHUB_RATE_LIMIT_STRATEGY` | `fixed-window` | `fixed-window` or `moving-window` |

**Admin-editable subset:** Site name, base URL, registration mode, verification requirement, min password length, all points values, all SMTP config — saved in `site_settings` table, applied live via `site_settings.apply_stored()` at startup and `site_settings.apply_live()` on save.

## Authentication & Sessions

- **Password hashing:** Argon2id via `pwdlib`'s recommended configuration
- **Sessions:** Starlette `SessionMiddleware` (itsdangerous-signed cookie), HttpOnly, SameSite=Lax, 14-day max age, HTTPS-only in production, secret key from `MOVIEHUB_SECRET_KEY`
- **CSRF:** random token stored in the session, compared in constant time on every POST via `check_csrf()`
- **Login lockout:** 5 failed attempts (per email) → 15-minute lockout, tracked in-memory
- **Role checks:** `require_roles(Role.ADMIN)` dependency, 403 on unauthorized
- **Global user injection:** `get_current_user()` runs on every request, sets `request.state.current_user`, available in templates as `current_user`

## Security Headers

Applied via `app.main` middleware:

```
Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://unpkg.com https://challenges.cloudflare.com; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; media-src 'self' https:; connect-src 'self' https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com; frame-ancestors 'none'; base-uri 'self'; form-action 'self'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
Strict-Transport-Security: max-age=31536000; includeSubDomains (production only)
```

**CSP allows `unsafe-inline`** because templates use inline `<script>` and `onclick=` handlers. HTMX and Tailwind are CDN-loaded.

## Rate Limiting

Per-route limits use `slowapi` over the `limits` library. One `Limiter` is constructed at import time in `app/core/ratelimit.py` from the `MOVIEHUB_RATE_LIMIT_*` settings; routers never build their own. Policies sit on the route decorators via `@limit(value, key_func=..., scope=..., error_message=..., exempt_when=...)`, and `@exempt` opts a route out entirely.

**Wiring in `app/main.py`:** `app.state.limiter = limiter`, the `RateLimitExceeded` exception handler is `rate_limit_exceeded`, and `RouteAwareSlowAPIMiddleware` is added before `SessionMiddleware` so the session is loaded when the key function runs. FastAPI 0.162 exposes included routers as lazy `_IncludedRouter` objects without `.endpoint`, which slowapi's stock middleware skips; the subclass resolves real routes through `fastapi.routing.iter_route_contexts()` so the general default limit also covers undecorated routes.

**Key functions** (all synchronous, session-only — no DB hit):

| Function | Key | Used for |
|---|---|---|
| `auth_or_ip` | `user:{id}` if signed in, else `ip:{addr}` | Default limit, "general API" routes |
| `per_ip` | `ip:{addr}` | Anonymous-reachable forms and public GETs |
| `account` | `account:{email}` from the submitted form | Sign-in, password reset; stacked with `per_ip` |
| `signed_in` | `user:{id}`, `""` when anonymous | Per-user half of IP + user pairs, with `exempt_when=anonymous` |
| `auth_only` | `user:{id}`, `"user:anonymous"` | User-only actions (logout, resend verification, display name) |

`client_ip()` returns the socket peer unless it is listed in `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`; only then is the left-most `X-Forwarded-For` entry (or `X-Real-IP`) used. A missing client address yields `"unknown"`. `exempt_when=no_account` / `anonymous` prevents stacked limits from double-counting requests that have no identity to key on.

**429 response:** `rate_limit_exceeded()` renders `errors/429.html` when the client accepts `text/html` on a non-`/api/` path, otherwise `JSONResponse({"error": "<message>"})`. It reuses slowapi's header injection for `X-RateLimit-Limit/Remaining/Reset` and `Retry-After` (delta-seconds). The message is the endpoint's `error_message` or a generic one, with any vague "Try again later." stripped and the real wait appended — `_wait_seconds()` reads the failing bucket's reset from the storage backend and `_wait_phrase()` renders it as "53 seconds", "3 minutes", "2 hours" or "1 day" (falling back to "a moment"). No internal detail is exposed.

**Editable policies:** every scoped limit registers itself in `_POLICY_DEFAULTS` (the decorator value is the default), and `POLICY_GROUPS` maps the 52 scopes to the labels the settings page shows. `set_policies()` / `set_default_limit()` store the live values and rebuild `limiter._route_limits` / `limiter._default_limits` in place — slowapi parses a limit string once at import, so this is what lets an edit take effect on the next request. The declared `Limit` objects are snapshotted on the first rebuild so `reset_policies()` (tests) and a cleared override always fall back to the decorator value. `site_settings.apply_live()` reads `rate_limit:<scope>` and `rate_limit_default` rows and applies them, so the panel save and the startup hydration take the same path.

**Exemptions:** `/api/events/stream` (long-lived SSE stream), `/healthz` (uptime probe), and static files. Tests set `MOVIEHUB_RATE_LIMIT_ENABLED=false`; `tests/test_rate_limit.py` re-enables the limiter and calls `limiter.reset()` + `reset_policies()` per test.

**Default endpoint limits** and the storage/worker caveat are documented in [`DEPLOYMENT.md`](DEPLOYMENT.md#rate-limiting). The full per-route table lives on the decorators.

## Database

- **Engine:** `create_async_engine()` with SQLite (dev/test) or PostgreSQL (production)
- **Sessions:** `AsyncSession` via `SessionLocal()` async context manager
- **Dependency injection:** `get_session()` yields a session, commits on success, rolls back on exception
- **Migrations:** Alembic async env, `Base.metadata` target, `uv run alembic -c app/alembic.ini upgrade head` on deploy (or `moviehub --migrate`)
- **No `create_all`:** Schema changes go through Alembic only
- **Connection health:** `/healthz` runs `SELECT 1`, returns 503 if DB unreachable

## Email System

- **Worker:** Background `asyncio.Task` started at app startup when mail is enabled and configured, polls `email_outbox` every 10s and drains 10 jobs at a time
- **Queue:** `EmailOutbox` table, status=`pending`/`processing`/`sent`/`failed`; PostgreSQL claims rows with `FOR UPDATE SKIP LOCKED`, SQLite flips status
- **Retry:** Backoff of 1, 2, then 4 minutes; max attempts from `MOVIEHUB_EMAIL_MAX_RETRIES` (default 3); recipient refusals fail permanently; jobs stuck in `processing` for 10+ minutes are re-queued
- **Templates:** Jinja2 HTML + optional TXT pairs in `app/templates/emails/`, `render_email(template_name, context)`
- **Deduplication:** caller-supplied `dedupe_key` prevents duplicate sends
- **Graceful shutdown:** Shutdown waits up to 30s for the worker task to stop

**SMTP config:** Editable in `/admin-panel/settings/`, applied live (no restart). Test-send action on the same page.

## IMDb Scraper

- **Script:** `app/scripts/import_imdb.py`, using the bundled `app/scripts/imdb_v2.py` GraphQL scraper (`get_title_details(url)`)
- **Sync implementation:** Uses `curl-cffi` for TLS fingerprinting (bypasses Cloudflare)
- **FastAPI integration:** `await asyncio.to_thread(v2.get_title_details, url)` in the admin import routes; the contribute flow calls `enrich_title()`
- **Fallback:** Scrape failure (network, parsing) falls back to manual form fields, never 500s the submission
- **Metadata:** Title, year, rating, votes, metascore, runtime, poster URL, description, directors, writers, actors, awards, box office
- **Data transformation:** `save_title(session, data)` creates a published Movie/Series row + taxonomies; `enrich_title(session, item, data)` fills an existing pending title and keeps its status

## Points System

- **Ledger:** Immutable `points_ledger` table, every row is a transaction (credit or charge)
- **Balance tracking:** `users.points_balance` (available), `points_reserved` (held). There is no lifetime column; `c9d0e1f2a3b4` dropped it
- **Idempotency:** Every transaction has a unique `idempotency_key`, retries deduplicated
- **Operations:**
  - `credit(user, amount, reason, key)` — add points, log entry
  - `charge(user, amount, reason, key)` — subtract, fail if balance insufficient
  - `reserve(user, amount, key)` — hold points (invites), released or forfeited later
  - `release(user, amount, key)` — convert reserved → available
- **Reasons enum:** `invitation_charge`, `invitation_refund`, `invitee_joined`, `contribution_reward`, `name_change`, `manual_adjustment`
- **Leaderboard:** `ORDER BY points_balance DESC, created_at ASC`, shows all roles (admins visible). Levels are derived from the current balance too

## Vault System

- **Links:** `vault_links` table, 2–10 links per title (label + URL)
- **Moderation:** Submissions go to `status=pending`, admins approve/reject in `/admin-panel/vault/`
- **Auto-approve:** Users with `can_auto_approve=True` bypass moderation, links approved + points credited instantly
- **Points reward:** Configurable per contribution, credited on approval with idempotency key `vaultlink:reward:{id}`
- **Display:** Links hidden behind click-to-reveal button, "Added by @username" attribution per link
- **IMDb links:** marked metadata only — filtered out of the displayed links (`kind != 'imdb'`); with no real links the panel shows "No links to show yet" plus a suggest-link form for signed-in users
- **Gate:** the panel renders when ≥2 links exist, or for any signed-in user (so they can suggest one); otherwise hidden
- **Admin editing:** movie/series edit forms reconcile links in place via `vault.replace_admin_links()` (blank URL removes, existing rows update, new rows append)
- **Title creation:** Submission with IMDb URL creates title as `draft` (or `published` if admin/auto-approve)

## Invite System

- **Flow:** Member creates invite → code sent via email → invitee registers → admin approves → inviter gets reward on verification
- **Code:** 32-byte random token, SHA256 hash stored
- **Cost:** Deducted via `points.reserve()` at invite creation, forfeited if revoked, released if expired
- **Reward:** Deferred until invitee verifies email (configurable; if verification disabled, paid on approval)
- **Expiry:** Configurable hours in settings, default 72h
- **Status:** `pending` → `accepted` (used) / `revoked` (canceled) / `expired` (timeout)

## Social System

Friends, member discovery, one-to-one private messaging, notifications, presence, and moderation. All real-time features run in-process and require a **single app worker** (see Deployment Considerations).

### Features

**Friend management**
- Send, accept, reject, cancel friend requests. If B already requested A, A's send resolves to an immediate friendship (reciprocal handling).
- Block removes the friendship, cancels pending requests in both directions, and prevents all future interaction.
- Member discovery at `/members/`: paginated directory with search, avatars, role badges, and per-viewer online/friend/block state.

**Private messaging**
- One-to-one conversations between any two members, gated by privacy (not just friendship).
- Privacy modes (`users.message_privacy`): `everyone` (default), `friends_only`, `nobody`. Read live on every send.
- Cursor-paginated history, full-text search over your own conversations, per-conversation mute, and delete-for-me (hides a message from your view only).
- A **Message** button appears on `/members/` and `/member/{username}/` whenever `can_message` allows it, independently of friendship status.

**Real-time chat (SSE + HTTP REST)** — see the protocol below.

**Notifications**
- Types: `friend_request_received`, `friend_request_accepted`, `new_message`. In-app only (no email/push).
- Unread badge in the header (desktop + mobile). Individual or mark-all-read. Muted conversations suppress new-message notifications.

**Moderation**
- Members report messages (in their own conversations) and user profiles.
- Admin queue `/admin-panel/social/reports/` (SUPER_ADMIN/ADMIN only) with CSRF-protected resolve/dismiss, every action written to `audit_log`.

### Models (`app/models/`)

- **friends.py**: `FriendRequest` (requester, recipient, status), `Friendship` (canonical pair `user_a < user_b`), `UserBlock`, `UserPresence`
- **messaging.py**: `Conversation` (canonical pair), `ConversationMember` (per-user mute + read cursor), `Message`, `MessageDeletion`, `Notification`, `MessageReport`, `UserReport`
- **user.py**: `message_privacy` column (`everyone` / `friends_only` / `nobody`, default `everyone`)

### Services (`app/services/`)

- **friends.py**: `send_request`, `accept_request`, `reject_request`, `cancel_request`, `remove_friend`, `block_user`, `unblock_user`, `status_between`
- **messaging.py**: `get_or_create_conversation`, `send_message` (idempotent, persist-before-notify), `load_history` (cursor pagination), `mark_read`, `conversation_unread`, `inbox`, `search_messages`, `edit_message`, `delete_message`, `toggle_reaction`, `set_muted`, `message_payload`
- **social_permissions.py**: `can_view_member`, `is_blocked`, `are_friends`, `can_message` (block → active → privacy, in that order)
- **presence.py**: `set_online`, `set_offline`, `last_seen`, `is_online_in_db`, `is_online_live` (TTL)
- **notifications.py**: `create_notification`, `unread_count`, `list_notifications`, `mark_read`, `mark_all_read`
- **reports.py**: `create_report`, `create_user_report`, `list_pending`, `review`, `review_user_report`
- **core/events.py**: `EventDispatcher` protocol, `InMemoryDispatcher`, `publish_event`, `format_sse`

### HTTP routes (`app/routers/community/`)

- **members.py**: `GET /members/` — directory, search
- **social_friends.py**: `GET /friends/`, `/friends/requests/`, `/friends/blocked/` + POST actions (send/accept/reject/cancel/remove/block/unblock)
- **messages.py**: `GET /messages/` inbox, `GET /messages/{user_id}/` conversation, `GET /messages/search/`, `POST /report/user/` + POST actions (send/read/mute/delete)
- **social_settings.py**: `GET/POST /settings/privacy/`
- **notifications.py**: `GET /notifications/`, mark-read, mark-all-read
- **events.py**: `GET /api/events/stream` Server-Sent Events stream (one per tab, all events for the user)
- **api_messages.py**: `POST /api/messages/{send,edit,delete,reactions,typing,read,presence,sync}` JSON mutations
- **public_profile.py**: `GET /member/{username}/` enriched with `friendship_status` and `message_allowed`
- **admin/social_moderation.py**: `GET /admin-panel/social/reports/` message + user report queues

### Real-time protocol (SSE + HTTP)

**One authenticated stream per browser tab** carries every event for the signed-in user: `GET /api/events/stream`, `text/event-stream`, authenticated by the normal session cookie — no token ever appears in a URL. All client→server actions are JSON `POST`s to `/api/messages/*` with the CSRF token in the body (EventSource cannot set headers).

**Event IDs and replay.** `MessageEvent` (`app/models/messages.py`) is both a transactional outbox and the single SSE `id:` namespace: one row per recipient per durable event, written in the same transaction as the domain change (`publish_event` in `app/core/events.py`). On reconnect the browser sends `Last-Event-ID` and the stream replays `id > last_event_id AND recipient_id = me` in ascending order before switching to live delivery. `dedupe_key` (unique) makes a retried or racing publish a no-op. Events are pruned after `EVENT_RETENTION_DAYS = 7` by a background task started with the app (hourly, independent of SMTP); an older cursor falls back to `POST /api/messages/sync`.

**Durable events** (get an `id:`, are replayed): `message.new`, `message.ack`, `message.delivered`, `message.edit`, `message.deleted`, `message.reaction`, `message.read`. **Ephemeral** (no `id:`, never replayed, never persisted): `message.typing`, `presence.change`.

**Framing** (`format_sse`): optional `id:`, then `event:`, then `data: <json>`. Heartbeat is the SSE comment `: ping` every 15s (`HEARTBEAT_SECONDS`), which is what keeps proxies from timing the stream out. Response headers: `Cache-Control: no-cache`, `X-Accel-Buffering: no`, `Connection: keep-alive`. Anonymous callers get `401` before any streaming starts.

**No DB session is held for the stream's lifetime** — replay opens and closes one, then the stream reads from the dispatcher queue. Delivery is in-process (`InMemoryDispatcher`, one bounded queue per live connection, so every open tab gets every event); `EventDispatcher` is the seam a Redis Pub/Sub implementation slots into later without touching the router or the client.

**HTTP mutation routes** (`app/routers/community/api_messages.py`) — every one re-checks membership and `can_message` (block → active → privacy) before writing:

| Route | Body | Effect |
|---|---|---|
| `POST /api/messages/send` | `conversation_id`, `content`, `client_msg_id?`, `reply_to_message_id?` | persist (idempotent on `client_msg_id`), publish `message.new` to recipient + `message.ack` to sender |
| `POST /api/messages/edit` | `message_id`, `content` | author only, any time while not deleted |
| `POST /api/messages/delete` | `message_id`, `scope` (`me`/`everyone`) | `me` → `MessageDeletion`; `everyone` → `deleted_for_all_at` (author only) |
| `POST /api/messages/reactions` | `message_id`, `emoji`, `action` (`add`/`remove`) | allowlisted emoji (`REACTION_EMOJIS`) |
| `POST /api/messages/typing` | `conversation_id`, `typing` | throttled 1.5s, ephemeral |
| `POST /api/messages/read` | `conversation_id`, `message_id` | advance cursor, publish `message.read` to sender |
| `POST /api/messages/presence` | — | refresh `last_seen_at` (throttled) |
| `POST /api/messages/sync` | `conversation_id`, `before?` | JSON history for reconnect catch-up |

Rate limits: sends/edits/deletes are capped by slowapi — send `30/min;300/hr` per user (shared scope `message_send` with the HTML send route), edit/delete `20/min`, reactions `60/min`, typing/read/presence/sync `120/min`. The legacy 1.5s per-user typing coalescing in `api_messages.py` still applies. Typing and presence are never written to Postgres (only the presence transition and the throttled `last_seen_at`).

**Presence.** Online iff the user has a live dispatcher connection **or** `last_seen_at` is within `PRESENCE_GRACE_SECONDS = 90` (`presence.is_online_live`). A crashed process therefore cannot leave a user "online" forever — the old `is_online` flag alone did.

**Client** (`app/static/js/chat.js`, loaded from `app/templates/base.html`): native `EventSource('/api/events/stream')` — the browser owns reconnect and `Last-Event-ID`, so replay is automatic. De-duplicates by event id and by rendered `data-message-id`; all mutations use `fetch()` with the CSRF token from `<meta name="csrf-token">`; each tab keeps its own stream, so every tab receives every event directly; on reconnect it calls `POST /api/messages/sync`; `401` shows a session-expired banner; browser notifications fire on `notification.new` when the tab is hidden. **No WebSocket API is used anywhere.**

### Social security

- **Auth**: HTTP routes use `get_current_user`; every social POST calls `check_csrf` (no exempt endpoint). The SSE stream is authenticated by the session cookie alone, exactly like any same-site GET; no token is ever placed in a URL. No client identity is trusted; the server always uses the session user, never a body's asserted `user_id`.
- **Authorization re-evaluated on every action**: `can_message` (block → active → privacy) on each send and each typing event, conversation membership before every read/sync, block checks before opening history, admin review gated by `require_roles`.
- **Block overrides everything**: blocks messaging, friend requests, typing events, and presence visibility. History rows are retained for the other participant and moderators.
- **Message privacy**: delete-for-me writes a `MessageDeletion` row (other copy untouched); delete-for-everyone blanks the content for both and publishes the change. Reported content renders only in the admin queue (restricted access, audited). Reasons capped at 500 chars, content at 4000.
- **Audit**: `log_action()` queues a row and does not commit — every caller commits after; `reports.review`/`review_user_report` queue then commit (`message_report.review`, `user_report.review`).
- **XSS**: Jinja autoescape on; the SSE client escapes before inserting (`escapeHtml` on `textContent`) and uses `textContent` for edits.
- **Datetime convention**: DB columns are `TIMESTAMP WITHOUT TIME ZONE`; every social service writes naive UTC via `_utcnow()` (`datetime.now(timezone.utc).replace(tzinfo=None)`). Writing an aware datetime 500s against Postgres — this broke `POST /friends/accept/` once. New social code must use `_utcnow()`; never introduce `datetime.utcnow()` or tz-aware values.

### Social known limits

- Single-process only: the in-process dispatcher splits live connections across workers; multi-process fan-out needs a Redis Pub/Sub `EventDispatcher` (the interface exists, the implementation does not). The `MessageEvent` log already gives it the cross-process log it would need.
- No push notifications (browser notifications only fire while a tab is open), no group conversations, no file attachments.
- Abuse throttling covers reports (`10/hr` per user), friend requests (`20–30/hr`), and messaging (see Rate Limiting); it is process-local until a shared storage backend is configured.
- Presence and typing state are lost on process restart by design; presence self-heals from the 90s heartbeat grace.

## Avatar System

Users set profile pictures with public HTTPS image URLs. MovieHub stores **only the URL** in PostgreSQL — no uploads, no local files, no proxy.

- **Columns on `users`:** `avatar_url` (VARCHAR 2048), `avatar_source` (VARCHAR 32: `custom_url`/`gravatar`/`dicebear`/`google`), `avatar_updated_at` (TIMESTAMP, naive UTC)
- **Service:** `app/services/avatar_service.py`
  - `validate_avatar_url(url)` — HTTPS-only, rejects dangerous schemes (`javascript:`, `data:`, `file:`, `ftp:`), embedded credentials, localhost, private/reserved IPs, URLs over 2048 chars
  - `get_gravatar_url(email)` — SHA-256 email hash; the email address is never exposed in the URL
  - `get_dicebear_url(seed, style="lorelei")` — consistent generated avatar from a stable seed
  - `get_default_avatar(user)` — DiceBear fallback using the user ID as seed
- **Route:** `POST /profile/avatar/` (CSRF-protected, authenticated, self-only) saves or resets the avatar
- **UI:** `/profile/edit/` has an avatar section with live client-side preview, save, and reset
- **Template helpers:** `avatar_url(user)` and `fallback_avatar_url(user)` Jinja2 globals in `app/core/templating.py`; `templates/macros/avatar.html` provides a `user_avatar` macro
- **Rendering:** `<img>` with `rounded-full`, `referrerpolicy="no-referrer"`, `loading="lazy"`, and an `onerror` fallback to DiceBear
- **Fallback hierarchy:** custom URL → DiceBear (seeded by user ID) → `onerror` fallback
- **CSP:** already allows `img-src 'self' data: https:`; no change needed

## Timezone Handling

- **Storage:** All `DATETIME` columns are naive UTC (no tzinfo)
- **Display:** `local_dt` Jinja filter converts to `Settings.local_zone` (IANA timezone from `MOVIEHUB_TIMEZONE`, resolved with `zoneinfo`; falls back to UTC if invalid)
- **Email timestamps:** `format_local_dt(value, fmt)` for email templates
- **Admin override:** Site timezone configurable via env var, affects all dates on public pages

## SEO

- **Meta descriptions:** Unique per page, generated by `meta_description(page_title, movie, series, heading)` helper (50–155 chars)
- **Sitemap:** `/sitemap.xml` lists all published movies/series with last-modified dates
- **Robots.txt:** `/robots.txt` allows all, points to sitemap
- **Slugs:** URL-safe ASCII slugs via `slugify()`, old slugs redirect via `slug_redirects` table
- **Structured data:** None yet (planned: JSON-LD schema.org Movie/TVSeries markup)

## Admin Panel

- **Access:** each route calls `require_roles(...)`. Most admin pages use `ADMIN_ROLES` (admin/super_admin); vault and contributions also allow editor. System settings, mail log, audit, and system information are super_admin only.
- **Sections:**
  - Dashboard: stats cards (movies, series, users, pending counts), recent activity
  - System settings: site, points, email config (one unified page)
  - Movies/Series: CRUD, IMDb import, bulk actions, season/episode management
  - Taxonomies: genres, categories, languages, countries (CRUD, sort order, activation)
  - Users: list, role changes, activation, auto-approve toggle
  - Applications: new account approval queue (approve/reject with note)
  - Vault: vault links moderation queue (approve/reject, per-link)
  - Contributions: legacy submission queue (deprecated)
  - Moderation: reviews and comments (pending queue, approved list, hide/delete, moderation note)
  - Mail log: email outbox history (sent/failed/pending)
  - Audit: immutable log of all admin actions
  - Analytics: view counts per title, visitor tracking
  - Social moderation: reported messages and user profiles at `/admin-panel/social/reports/`
  - System information: version, build/commit info, environment (`/admin-panel/system/`, super admin only)
- **Sidebar:** Two-level nav (desktop + mobile), active state via `path.startswith()` with `exact=true` for Dashboard

## Testing

- **Framework:** pytest, pytest-asyncio (function-scoped loop)
- **DB isolation:** Each test gets a temp SQLite file, schema created via `Base.metadata.create_all()`, cleaned up after
- **Test client:** FastAPI `TestClient` (httpx transport), `with TestClient(app) as client:`
- **Factories:** Seed helpers in conftest (`_seed_user()`, `_seed_movie()`, etc.)
- **Coverage:** 301 tests (26 SSE, 26 social, 30 rate-limit), no coverage gate configured (`pytest-cov` is not a project dependency)
- **Test categories:**
  - `test_foundation.py`, `test_foundation_fixes.py`: healthz, homepage, 404, regression fixes
  - `test_auth.py`, `test_password_reset.py`: login, register, logout, CSRF, password reset, email verification, settings save
  - `test_catalog.py`, `test_search.py`, `test_import_imdb_route.py`: movie/series CRUD, search, filters, IMDb import
  - `test_vault.py`: contribute flow, moderation, auto-approve, min-2-links rule (largest suite, 52)
  - `test_points.py`, `test_add_points.py`: credit, charge, reserve, idempotency, manual credit script
  - `test_profile_dashboard.py`, `test_admin_essentials.py`, `test_admin_dashboard_links.py`, `test_admin_system_info.py`: profile, sidebar active state, admin dashboard, role gates, build info
  - `test_uploads.py`: external image URL validation, admin poster/backdrop links, admin vault link editing
  - `test_avatar.py`: avatar URL validation, Gravatar/DiceBear helpers, save/reset, header/profile rendering
  - `test_timezone.py`: local_dt filter, email timestamp formatting
  - `test_security_fixes.py`: CSRF, login lockout, password validation
  - `test_header.py`: header rendering and navigation
  - `test_social_friends.py`: send/accept/reject/cancel/remove requests, block/unblock, reciprocal handling
  - `test_social_messaging.py`: send message, load history, mark read, mute/unmute, delete-for-me, search, privacy gates
  - `test_social_pages.py`: members directory, friends list, inbox, conversation, notifications, social settings
  - `test_social_reports.py`: report message/user, admin moderation, audit
  - `test_sse_events.py`: SSE auth, replay, dedupe, typing/presence, receipts, reactions, edit/delete, CSRF, multi-tab (26)
  - `test_rate_limit.py`: under/over limit, 429 shape + `Retry-After`, per-IP vs per-user identity, forwarded-header trust, default limit on undecorated routes, disabled limiter, SSE and `/healthz` exemptions (24)

## Deployment Considerations

- **Database:** PostgreSQL 14+ (Neon, Supabase, AWS RDS)
- **Migrations:** `uv run alembic -c app/alembic.ini upgrade head` on every deploy (or `moviehub --migrate`)
- **Static files:** Mounted at `/static` from `app/static`; serve via CDN in front if desired
- **Email worker + SSE dispatcher:** Both run in-process. **Run one app process** for single-server deployments. Email claiming already uses `SELECT … FOR UPDATE SKIP LOCKED` on PostgreSQL, but a multi-worker SSE deploy still needs a Redis Pub/Sub `EventDispatcher` (the seam exists). The reverse proxy must disable buffering for `text/event-stream` (`proxy_buffering off`, `proxy_http_version 1.1`, long `proxy_read_timeout`).
- **Secret key:** Generate via `python -c "import secrets; print(secrets.token_urlsafe(32))"`, set `MOVIEHUB_SECRET_KEY`
- **HTTPS:** Reverse proxy (Caddy, Nginx) handles TLS, app sets `https_only=True` in production
- **Health check:** `/healthz` endpoint for orchestrator liveness probe (exempt from rate limiting)
- **Rate limiting:** `memory://` counters are per process — set `MOVIEHUB_RATE_LIMIT_STORAGE_URI=redis://…` when running more than one worker, and list the load balancer in `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES` so per-IP limits see real clients
- **Logs:** Uvicorn writes to stdout, structured JSON recommended (gunicorn + uvicorn workers in prod)

## Decisions & Deviations

- **No Node/React:** Jinja2 SSR keeps the stack simple, HTMX provides interactivity without a build step
- **CDN for Tailwind/HTMX:** Development convenience; production should inline or vendor them with SRI hashes
- **Sync IMDb scraper:** curl-cffi is sync-only, wrapped in `asyncio.to_thread()` to avoid blocking
- **SSE + HTTP REST for real-time:** Native `EventSource` over one stream per session; no WebSocket runtime, no Ably, no Socket.IO. Reconnect uses `Last-Event-ID` replay from the `MessageEvent` outbox.
- **No Redis:** Caching deferred until traffic justifies it; in-memory login lockout is ephemeral, and the rate limiter defaults to `memory://` (switch `MOVIEHUB_RATE_LIMIT_STORAGE_URI` to Redis before running multiple workers)
- **Email password in DB:** Stored plaintext in `site_settings` (admin-only table); encrypting it adds complexity without meaningful security gain (admin can read .env too)
- **Session-based auth:** Simpler than JWT for server-rendered HTML; no token refresh complexity
- **Points ledger immutability:** No UPDATE/DELETE, every correction is a new credit/charge row

## Open Decisions

1. **Content rights:** Vault links must point to authorized, public-domain, or licensed content
2. **Hosting target:** Render (easiest), PythonAnywhere (cheap), VPS (control)
3. **Redis caching:** Add when page load times exceed 2s or DB queries slow down
4. **TMDB API:** Alternative to IMDb scraping if Cloudflare blocks curl-cffi

## References

- **PRD:** `docs/PRD.md` (product requirements)
- **Schema:** `docs/DATABASE_SCHEMA.md` (full DDL)
- **Design system:** `docs/DESIGN_SYSTEM.md` (Tailwind tokens, components)
- **Implementation:** `docs/IMPLEMENTATION_PLAN.md` (build phases)
- **Testing:** `docs/TESTING.md` (test strategy, fixtures)
- **CLAUDE.md:** Repository root (AI assistant guidelines, project overview)
