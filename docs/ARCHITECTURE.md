# MovieHub Architecture

**Last updated:** December 2026

## Stack

- Python 3.12, FastAPI, Starlette, Uvicorn, Pydantic v2 and pydantic-settings
- SQLAlchemy 2.x async sessions (`asyncpg` for PostgreSQL, `aiosqlite` for SQLite fallback), Alembic
- Jinja2 server-rendered HTML, HTMX for partial updates, Tailwind CSS CDN
- pwdlib (Argon2id) and itsdangerous for auth
- aiosmtplib for async SMTP, background email worker
- curl-cffi for IMDb scraping (sync, wrapped in `asyncio.to_thread`)
- pytest with FastAPI `TestClient` (httpx transport), 224 tests (26 SSE + 24 social)
- Dependency management: uv

No Node, React, Django, or separate frontend build.

## Layout

```
app/
  main.py                     App factory, middleware, router registration
  core/
    config.py                 Settings (MOVIEHUB_* env), secret validation, timezone
    database.py               Async engine, SessionLocal, get_session dependency, Base
    templating.py             Jinja2 instance, filters, globals, meta_description helper
    security.py               Argon2 hasher, password_problem, login lockout, CSRF
    events.py                 EventDispatcher protocol, InMemoryDispatcher, publish_event(), format_sse(), prune_events()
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
    friends.py                FriendRequest, Friendship, UserBlock
    messaging.py              Conversation, ConversationMember, Message, MessageDeletion, Notification, UserReport
    messages.py               MessageReaction, MessageEvent (outbox + SSE event-ID namespace)
  services/
    admin_log.py              log_action(session, actor, action, target, detail)
    analytics.py              is_bot(), record_view()
    avatar_service.py         validate_avatar_url(), get_gravatar_url(), get_dicebear_url(), get_default_avatar()
    email.py                  render_email(), send_message()
    email_worker.py           worker_loop() background task
    invitations.py            new_invite_code(), pay_pending_invite_rewards()
    media.py                  slugify(), unique_slug(), safe_url()
    points.py                 credit(), charge(), reserve(), release(), can_invite(), level_for()
    reputation.py             Leaderboard query helpers
    site_settings.py          get_value(), set_value(), stored_overrides(), apply_live(), apply_stored()
    tokens.py                 new_token(), consume_token()
    validation.py             valid_uuids()
    vault.py                  Vault link query helpers
    social_permissions.py     can_view_member(), is_blocked(), can_message(), privacy_of()
    friends.py                send_request(), accept_request(), reject_request(), cancel_request(), remove_friend(), status_between()
    messaging.py              get_or_create_conversation(), send_message(), load_history(), mark_read(), mute/unmute(), delete_for_me(), search_messages(), edit_message(), delete_message(), toggle_reaction(), message_payload()
    notifications.py          create_notification(), unread_count(), mark_read(), mark_all_read()
    presence.py               In-process presence registry + DB last_seen persistence + is_online_live() (90s TTL)
    reports.py                create/review/dismiss report, audit via admin_log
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
      profile.py              GET /profile/, /edit-profile/, POST /change-name/
    member/
      community.py            GET/POST /contribute/, /my/invites/, /my/favorites/, /my/watchlist/
      features.py             GET/POST /movie/{slug}/favorite/, /series/{slug}/watchlist/, etc.
      social.py               POST /movie/{slug}/review/, /series/{slug}/review/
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
      social_moderation.py    GET/POST /admin-panel/social-reports/ (reported messages)
  scripts/
    create_admin.py           CLI: create super_admin user
    import_imdb.py            IMDb scraper (sync, curl-cffi), scrape(), save_title(), enrich_title()
    add_points.py             CLI: manual points adjustment
templates/
  base.html                   Shared layout (head, header, footer, flash messages, CSP meta)
  errors/404.html
  public/                     home.html, movies_list.html, movie_detail.html, series_list.html, series_detail.html, search.html, person.html, help.html
  auth/                       login.html, register.html, profile.html, edit_profile.html, forgot_password.html, reset_password.html
  member/                     contribute.html, invites.html, favorites.html, watchlist.html
  community/                  leaderboard.html, member_profile.html, members.html, friends.html, friend_requests.html, blocked_users.html, social_settings.html, notifications.html
  messaging/                  inbox.html, conversation.html, search.html
  admin/                      base.html, dashboard.html, settings.html, mail_log.html, movies_list.html, movie_form.html, series_list.html, series_form.html, taxonomies.html, users.html, applications.html, contributions.html, vault.html, vault_titles.html, vault_title.html, moderation.html, audit.html, analytics.html, social_reports.html
  admin/partials/             sidebar.html
  components/                 header.html, footer.html
  macros/                     avatar.html (user_avatar macro)
  emails/                     verification.html, invitation.html, password_reset.html, test_email.html
static/
  css/app.css                 Minimal overrides (Tailwind CDN does the rest)
  js/                         chat.js (EventSource + fetch client)
migrations/                   Alembic (async env, metadata = Base.metadata), 21 revisions
tests/                        conftest.py (temp DB, test client), test_*.py (224 tests: 23 files, 26 SSE)
docs/                         This file, PRD.md, DATABASE_SCHEMA.md, DESIGN_SYSTEM.md, IMPLEMENTATION_PLAN.md, TESTING.md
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
| `MOVIEHUB_TIMEZONE` | `UTC` | Display timezone (pytz name, e.g. `Asia/Dhaka`) |
| `MOVIEHUB_REGISTRATION_MODE` | `invite_only` | `invite_only` or `public` |
| `MOVIEHUB_REQUIRE_EMAIL_VERIFICATION` | `True` | Defer referral rewards until verified |
| `MOVIEHUB_POINTS_PER_APPROVED_CONTRIBUTION` | `25` | Reward for approved vault link |
| `MOVIEHUB_POINTS_PER_INVITED_MEMBER` | `1000` | Cost to send invite |
| `MOVIEHUB_POINTS_PER_NAME_CHANGE` | `0` | Cost to change display name (0 = free) |
| `MOVIEHUB_INVITATION_EXPIRY_HOURS` | `72` | Invite link lifetime |
| `MOVIEHUB_MAX_UPLOAD_BYTES` | `10485760` | 10 MiB upload limit |
| `MOVIEHUB_MAIL_ENABLED` | `False` | Enable email sending |
| `MOVIEHUB_SMTP_HOST` | `smtp.gmail.com` | |
| `MOVIEHUB_SMTP_PORT` | `587` | |
| `MOVIEHUB_SMTP_USERNAME` | `""` | |
| `MOVIEHUB_SMTP_PASSWORD` | `""` | App password, not account password |
| `MOVIEHUB_SMTP_USE_TLS` | `True` | STARTTLS on port 587 |
| `MOVIEHUB_SMTP_USE_SSL` | `False` | True for port 465, False for STARTTLS 587 |
| `MOVIEHUB_SMTP_TIMEOUT` | `20` | Seconds |
| `MOVIEHUB_MAIL_FROM_ADDRESS` | `noreply@example.com` | |
| `MOVIEHUB_MAIL_FROM_NAME` | `MovieHub` | |
| `MOVIEHUB_SUPPORT_EMAIL` | `support@example.com` | Help page contact link |
| `MOVIEHUB_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES` | `30` | Reset link lifetime |
| `MOVIEHUB_EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS` | `24` | Verification link lifetime |
| `MOVIEHUB_EMAIL_MAX_RETRIES` | `3` | Max delivery attempts per message |
| `MOVIEHUB_EMAIL_WORKER_INTERVAL_SECONDS` | `10` | Outbox poll interval |
| `MOVIEHUB_RESEND_VERIFICATION_COOLDOWN_SECONDS` | `60` | Throttle between verification emails |

**Admin-editable subset:** Site name, base URL, registration mode, verification requirement, min password length, all points values, all SMTP config — saved in `site_settings` table, applied live via `site_settings.apply_stored()` at startup and `site_settings.apply_live()` on save.

## Authentication & Sessions

- **Password hashing:** Argon2id via `pwdlib` (time cost 2, memory cost 19456 KiB, parallelism 1)
- **Sessions:** Starlette `SessionMiddleware`, HttpOnly, SameSite=Lax, 14-day max age, HTTPS-only in production, secret key from `MOVIEHUB_SECRET_KEY`
- **CSRF:** `itsdangerous` token in session, validated on every POST via `check_csrf()`
- **Login lockout:** 5 failed attempts (per email) → 15-minute lockout, tracked in-memory
- **Role checks:** `require_roles(Role.ADMIN)` dependency, 403 on unauthorized
- **Global user injection:** `get_current_user()` runs on every request, sets `request.state.current_user`, available in templates as `current_user`

## Security Headers

Applied via `app.main` middleware:

```
Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://unpkg.com; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; media-src 'self' https:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
Strict-Transport-Security: max-age=31536000; includeSubDomains (production only)
```

**CSP allows `unsafe-inline`** because templates use inline `<script>` and `onclick=` handlers. HTMX and Tailwind are CDN-loaded.

## Database

- **Engine:** `create_async_engine()` with SQLite (dev/test) or PostgreSQL (production)
- **Sessions:** `AsyncSession` via `SessionLocal()` async context manager
- **Dependency injection:** `get_session()` yields a session, commits on success, rolls back on exception
- **Migrations:** Alembic async env, `Base.metadata` target, `upgrade head` on deploy
- **No `create_all`:** Schema changes go through Alembic only
- **Connection health:** `/healthz` runs `SELECT 1`, returns 503 if DB unreachable

## Email System

- **Worker:** Background `asyncio.Task` started at app startup, polls `email_outbox` every 10s
- **Queue:** `EmailOutbox` table, status=`pending`/`sent`/`failed`
- **Retry:** Exponential backoff (10s, 30s, 90s, 270s, 810s), max 5 attempts, then gives up
- **Templates:** Jinja2 HTML+text pairs in `templates/emails/`, `render_email(template_name, context)`
- **Deduplication:** `dedupe_key` (template+recipient hash) prevents duplicate sends
- **Graceful shutdown:** Worker drains queue for up to 30s on app shutdown

**SMTP config:** Editable in `/admin-panel/settings/`, applied live (no restart). Test-send action on the same page.

## IMDb Scraper

- **Script:** `app/scripts/import_imdb.py`, entry point `scrape(url)` → dict
- **Sync implementation:** Uses `curl-cffi` for TLS fingerprinting (bypasses Cloudflare)
- **FastAPI integration:** `await asyncio.to_thread(scrape, url)` to avoid blocking event loop
- **Fallback:** Scrape failure (network, parsing) falls back to manual form fields, never 500s the submission
- **Metadata:** Title, year, rating, votes, metascore, runtime, poster, description, directors, writers, actors, awards, box office
- **Data transformation:** `save_title(session, data, kind)` creates Movie/Series row + taxonomies, returns ID

## Points System

- **Ledger:** Immutable `points_ledger` table, every row is a transaction (credit or charge)
- **Balance tracking:** `users.points_balance` (available), `points_reserved` (held), `points_lifetime` (total earned, leaderboard sort)
- **Idempotency:** Every transaction has a unique `idempotency_key`, retries deduplicated
- **Operations:**
  - `credit(user, amount, reason, key)` — add points, log entry
  - `charge(user, amount, reason, key)` — subtract, fail if balance insufficient
  - `reserve(user, amount, key)` — hold points (invites), released or forfeited later
  - `release(user, amount, key)` — convert reserved → available
- **Reasons enum:** `contribution_approved`, `invitee_joined`, `name_change`
- **Leaderboard:** `ORDER BY points_lifetime DESC`, shows all roles (admins visible)

## Vault System

- **Links:** `vault_links` table, 2–10 links per title (label + URL)
- **Moderation:** Submissions go to `status=pending`, admins approve/reject in `/admin-panel/vault/`
- **Auto-approve:** Users with `can_auto_approve=True` bypass moderation, links approved + points credited instantly
- **Points reward:** Configurable per contribution, credited on approval with idempotency key `vaultlink:reward:{id}`
- **Display:** Links hidden behind click-to-reveal button, "Added by @username" attribution per link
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
| `POST /api/messages/typing` | `conversation_id`, `typing` | throttled 2s, ephemeral |
| `POST /api/messages/read` | `conversation_id`, `message_id` | advance cursor, publish `message.read` to sender |
| `POST /api/messages/presence` | — | refresh `last_seen_at` (throttled) |
| `POST /api/messages/sync` | `conversation_id`, `before?` | JSON history for reconnect catch-up |

Rate limits: typing 2s per user; sends capped at 30 per 60s per user. Typing and presence are never written to Postgres (only the presence transition and the throttled `last_seen_at`).

**Presence.** Online iff the user has a live dispatcher connection **or** `last_seen_at` is within `PRESENCE_GRACE_SECONDS = 90` (`presence.is_online_live`). A crashed process therefore cannot leave a user "online" forever — the old `is_online` flag alone did.

**Client** (`static/js/chat.js`, loaded from `templates/base.html`): native `EventSource('/api/events/stream')` — the browser owns reconnect and `Last-Event-ID`, so replay is automatic. De-duplicates by event id and by rendered `data-message-id`; all mutations use `fetch()` with the CSRF token from `<meta name="csrf-token">`; each tab keeps its own stream, so every tab receives every event directly; on reconnect it calls `POST /api/messages/sync`; `401` shows a session-expired banner; browser notifications fire on `notification.new` when the tab is hidden. **No WebSocket API is used anywhere.**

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
- No abuse throttling on report creation.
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
- **Display:** `local_dt` Jinja filter converts to `Settings.local_zone` (pytz timezone from `MOVIEHUB_TIMEZONE`)
- **Email timestamps:** `format_local_dt(value, fmt)` for email templates
- **Admin override:** Site timezone configurable via env var, affects all dates on public pages

## SEO

- **Meta descriptions:** Unique per page, generated by `meta_description(page_title, movie, series, heading)` helper (50–155 chars)
- **Sitemap:** `/sitemap.xml` lists all published movies/series with last-modified dates
- **Robots.txt:** `/robots.txt` allows all, points to sitemap
- **Slugs:** URL-safe ASCII slugs via `slugify()`, old slugs redirect via `slug_redirects` table
- **Structured data:** None yet (planned: JSON-LD schema.org Movie/TVSeries markup)

## Admin Panel

- **Access:** `require_roles(Role.ADMIN | Role.SUPER_ADMIN | Role.EDITOR)` on all admin routes
- **Sections:**
  - Dashboard: stats cards (movies, series, users, pending counts), recent activity
  - System settings: site, points, email config (one unified page)
  - Movies/Series: CRUD, IMDb import, bulk actions, season/episode management
  - Taxonomies: genres, categories, languages, countries (CRUD, sort order, activation)
  - Users: list, role changes, activation, auto-approve toggle
  - Applications: new account approval queue (approve/reject with note)
  - Vault: vault links moderation queue (approve/reject, per-link)
  - Contributions: legacy submission queue (deprecated)
  - Moderation: reviews, comments (approve/reject)
  - Mail log: email outbox history (sent/failed/pending)
  - Audit: immutable log of all admin actions
  - Analytics: view counts per title, visitor tracking
- **Sidebar:** Two-level nav (desktop + mobile), active state via `path.startswith()` with `exact=true` for Dashboard

## Testing

- **Framework:** pytest, pytest-asyncio (function-scoped loop)
- **DB isolation:** Each test gets a temp SQLite file, schema created via `Base.metadata.create_all()`, cleaned up after
- **Test client:** FastAPI `TestClient` (httpx transport), `with TestClient(app) as client:`
- **Factories:** Seed helpers in conftest (`_seed_user()`, `_seed_movie()`, etc.)
- **Coverage:** 224 tests (26 SSE), ~85% line coverage (run `pytest --cov=app`)
- **Test categories:**
  - `test_foundation.py`: healthz, homepage, 404
  - `test_auth.py`: login, register, logout, CSRF, password reset, email verification, settings save
  - `test_catalog.py`: movie/series CRUD, search, filters, IMDb import
  - `test_vault.py`: contribute flow, moderation, auto-approve, min-2-links rule
  - `test_points.py`: credit, charge, reserve, idempotency
  - `test_profile_dashboard.py`: sidebar active state, profile display
  - `test_admin_essentials.py`: admin dashboard, role gates
  - `test_uploads.py`: poster/backdrop upload
  - `test_timezone.py`: local_dt filter, email timestamp formatting
  - `test_security_fixes.py`: CSRF, login lockout, password validation
  - `test_social_friends.py`: send/accept/reject/cancel/remove requests, block/unblock, reciprocal handling
  - `test_social_messaging.py`: send message, load history, mark read, mute/unmute, delete-for-me, search, privacy gates
  - `test_social_pages.py`: members directory, friends list, inbox, conversation, notifications, social settings
  - `test_social_reports.py`: report message, admin moderation, audit

## Deployment Considerations

- **Database:** PostgreSQL 14+ (Neon, Supabase, AWS RDS)
- **Migrations:** `alembic upgrade head` on every deploy
- **Static files:** Mount `/static` and `/uploads` via Starlette, or serve via CDN (Cloudflare, S3+CloudFront)
- **Email worker + SSE dispatcher:** Both run in-process. **Run one app process** for single-server deployments. Multi-worker setups require a Redis Pub/Sub `EventDispatcher` (the seam already exists) and `SELECT … FOR UPDATE SKIP LOCKED` for email claiming. The reverse proxy must disable buffering for `text/event-stream` (`proxy_buffering off`, `proxy_http_version 1.1`, long `proxy_read_timeout`).
- **Secret key:** Generate via `python -c "import secrets; print(secrets.token_urlsafe(32))"`, set `MOVIEHUB_SECRET_KEY`
- **HTTPS:** Reverse proxy (Caddy, Nginx) handles TLS, app sets `https_only=True` in production
- **Health check:** `/healthz` endpoint for orchestrator liveness probe
- **Logs:** Uvicorn writes to stdout, structured JSON recommended (gunicorn + uvicorn workers in prod)

## Decisions & Deviations

- **No Node/React:** Jinja2 SSR keeps the stack simple, HTMX provides interactivity without a build step
- **CDN for Tailwind/HTMX:** Development convenience; production should inline or vendor them with SRI hashes
- **Sync IMDb scraper:** curl-cffi is sync-only, wrapped in `asyncio.to_thread()` to avoid blocking
- **SSE + HTTP REST for real-time:** Native `EventSource` over one stream per session; no WebSocket runtime, no Ably, no Socket.IO. Reconnect uses `Last-Event-ID` replay from the `MessageEvent` outbox.
- **No Redis:** Caching deferred until traffic justifies it; in-memory login lockout is ephemeral
- **Email password in DB:** Stored plaintext in `site_settings` (admin-only table); encrypting it adds complexity without meaningful security gain (admin can read .env too)
- **Session-based auth:** Simpler than JWT for server-rendered HTML; no token refresh complexity
- **Points ledger immutability:** No UPDATE/DELETE, every correction is a new credit/charge row

## Open Decisions

1. **Content rights:** Vault links must point to authorized, public-domain, or licensed content
2. **Hosting target:** Render (easiest), PythonAnywhere (cheap), VPS (control) → affects upload storage strategy
3. **Redis caching:** Add when page load times exceed 2s or DB queries slow down
4. **TMDB API:** Alternative to IMDb scraping if Cloudflare blocks curl-cffi

## References

- **PRD:** `docs/PRD.md` (product requirements)
- **Schema:** `docs/DATABASE_SCHEMA.md` (full DDL)
- **Design system:** `docs/DESIGN_SYSTEM.md` (Tailwind tokens, components)
- **Implementation:** `docs/IMPLEMENTATION_PLAN.md` (build phases)
- **Testing:** `docs/TESTING.md` (test strategy, fixtures)
- **CLAUDE.md:** Repository root (AI assistant guidelines, project overview)
