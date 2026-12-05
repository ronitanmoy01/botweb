# MovieHub Architecture

**Last updated:** December 2026

## Stack

- Python 3.12, FastAPI, Starlette, Uvicorn, Pydantic v2 and pydantic-settings
- SQLAlchemy 2.x async sessions (`asyncpg` for PostgreSQL, `aiosqlite` for SQLite fallback), Alembic
- Jinja2 server-rendered HTML, HTMX for partial updates, Tailwind CSS CDN
- pwdlib (Argon2id) and itsdangerous for auth
- aiosmtplib for async SMTP, background email worker
- curl-cffi for IMDb scraping (sync, wrapped in `asyncio.to_thread`)
- pytest with FastAPI `TestClient` (httpx transport), 171 tests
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
  community/                  leaderboard.html, member_profile.html
  admin/                      base.html, dashboard.html, settings.html, mail_log.html, movies_list.html, movie_form.html, series_list.html, series_form.html, taxonomies.html, users.html, applications.html, contributions.html, vault.html, vault_titles.html, vault_title.html, moderation.html, audit.html, analytics.html
  admin/partials/             sidebar.html
  components/                 header.html, footer.html
  macros/                     avatar.html (user_avatar macro)
  emails/                     verification.html, invitation.html, password_reset.html, test_email.html
static/css/app.css            Minimal overrides (Tailwind CDN does the rest)
migrations/                   Alembic (async env, metadata = Base.metadata)
tests/                        conftest.py (temp DB, test client), test_*.py (171 tests)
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
- **Coverage:** 171 tests, ~85% line coverage (run `pytest --cov=app`)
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

## Deployment Considerations

- **Database:** PostgreSQL 14+ (Neon, Supabase, AWS RDS)
- **Migrations:** `alembic upgrade head` on every deploy
- **Static files:** Mount `/static` and `/uploads` via Starlette, or serve via CDN (Cloudflare, S3+CloudFront)
- **Email worker:** Runs in-process, no Celery/RQ needed; for multi-worker setups, only one worker should run the email loop (use a lock or dedicated worker process)
- **Secret key:** Generate via `python -c "import secrets; print(secrets.token_urlsafe(32))"`, set `MOVIEHUB_SECRET_KEY`
- **HTTPS:** Reverse proxy (Caddy, Nginx) handles TLS, app sets `https_only=True` in production
- **Health check:** `/healthz` endpoint for orchestrator liveness probe
- **Logs:** Uvicorn writes to stdout, structured JSON recommended (gunicorn + uvicorn workers in prod)

## Decisions & Deviations

- **No Node/React:** Jinja2 SSR keeps the stack simple, HTMX provides interactivity without a build step
- **CDN for Tailwind/HTMX:** Development convenience; production should inline or vendor them with SRI hashes
- **Sync IMDb scraper:** curl-cffi is sync-only, wrapped in `asyncio.to_thread()` to avoid blocking
- **No WebSocket:** Future feature for real-time notifications; SSE or polling for now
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
