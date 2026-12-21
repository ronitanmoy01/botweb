# MovieHub

A community-driven movie and TV series discovery platform with content moderation, secure vault links, and a points-based reputation system. Built with FastAPI, Jinja2 SSR, and SQLAlchemy async.

**Status:** Production-ready | **Version:** 0.0.1 | **Tests:** 301 passing (25 files) | **Migration head:** `e2d4c8f7a1b3e5d9` (21 revisions)

This file mirrors `AGENTS.md` for Claude-based tooling. Keep both in sync.

---

## Quick Start

```bash
# Install dependencies
uv sync

# Set up environment
cp .env.example .env
# Edit .env: set MOVIEHUB_DATABASE_URL, MOVIEHUB_SECRET_KEY, SMTP credentials

# Run migrations (the Alembic config lives in the app package)
uv run alembic -c app/alembic.ini upgrade head
# or: uv run moviehub --migrate

# Create super admin
uv run python -m app.scripts.create_admin

# Start development server
uv run uvicorn app.main:app --reload
```

Visit `http://localhost:8000` and log in with your super admin credentials.

---

## Architecture Overview

| Layer | Technology | Notes |
|-------|------------|-------|
| **Backend** | Python 3.12, FastAPI (async) | All routes are `async def`, no sync blocking |
| **Database** | PostgreSQL (prod), SQLite (dev/test) | SQLAlchemy 2.x with async sessions |
| **Frontend** | Jinja2 SSR, HTMX, Tailwind CSS CDN | No build step, no Node |
| **Auth** | Argon2id, session-based | 14-day expiry, CSRF on every POST, login lockout after 5 failures |
| **Rate limiting** | slowapi (+ `limits`) | One central `Limiter` in `app/core/ratelimit.py`; per-route policies on decorators (default `120/min`); every policy + the default editable live from the admin settings panel |
| **Email** | aiosmtplib + background worker | Retry with backoff, DB-backed outbox |
| **Testing** | pytest, integration-first | 301 tests (~108s), temp SQLite per test |

**Key architectural choices:**
- **Async everywhere:** No sync DB calls, no thread pools
- **No build step:** Tailwind/HTMX from CDN, Jinja2 renders server-side
- **Migrations only:** Schema changes via Alembic, never `create_all()` in production
- **Integration tests:** Real routes, real DB (temp SQLite), no internal mocks

---

## Project Structure

`app/` is the importable package and owns every runtime resource, so the wheel
carries templates, static files, migrations, and `alembic.ini`.

```
botweb/
├── app/
│   ├── main.py            App factory, middleware, 37 routers, lifespan tasks
│   ├── cli.py             `moviehub` console entry (serve, --migrate)
│   ├── version.py         __version__ = "0.0.1"
│   ├── alembic.ini        Alembic config (script_location = %(here)s/migrations)
│   ├── core/              Config (Settings), database (async engine), templating, security, events, turnstile, ratelimit (slowapi)
│   ├── models/            SQLAlchemy models (users, catalog, community, vault, email, tokens, analytics, audit, settings, friends, messaging, messages)
│   ├── services/          Business logic (points ledger, invitations, vault, email worker, site_settings, media, social, presence, reports)
│   ├── routers/           HTTP routes grouped by audience:
│   │   ├── public/        Home, catalog (movies/series), search, person detail
│   │   ├── auth/          Login, register, profile, password reset, email verification
│   │   ├── member/        Contribute, invites, favorites, watchlist, reviews, points
│   │   ├── community/     Leaderboard, public profiles, members, friends, messages, notifications, chat
│   │   └── admin/         Dashboard, settings, movies, series, taxonomies, users, vault, moderation, audit, analytics, social, system
│   ├── dependencies/      FastAPI dependencies (get_current_user, require_roles, CSRF helpers)
│   ├── scripts/           CLI tools (create_admin, import_imdb + imdb_v2, add_points, seed_taxonomies)
│   ├── migrations/        Alembic env.py + 21 revisions (head e2d4c8f7a1b3e5d9)
│   ├── templates/         79 HTML + 6 TXT Jinja2 templates
│   └── static/            css/app.css, js/chat.js, images/imdb-link.png
├── tests/                 pytest (301 tests across 25 files + conftest.py, _probe_social_routes.py)
├── docs/                  PRD, ARCHITECTURE, DATABASE_SCHEMA, DESIGN_SYSTEM, IMPLEMENTATION_PLAN, TESTING, DEPLOYMENT, PROJECT_COMPLETE
├── .env.example           All MOVIEHUB_* env vars documented
├── AGENTS.md              Generic agent guide (mirrors this file)
├── CLAUDE.md              This file
└── README.md              User-facing README
```

---

## Core Features

### 1. Content Catalog
- **Movies & TV series** with full metadata (title, year, rating, runtime, votes, metascore, box office, awards, cast, crew)
- **Cloudflare Turnstile bot protection** on login, register, password reset, and email verification forms
- **Seasons & episodes** nested under series
- **Taxonomies:** Genres, categories, languages, countries (many-to-many)
- **Status workflow:** Draft → Published → Archived, with featured/exclusive flags
- **IMDb import:** Fetches metadata with the bundled `app/scripts/imdb_v2.py` scraper (curl-cffi, run via `asyncio.to_thread`), falls back to manual entry
- **Images:** Poster/backdrop are external HTTPS URLs validated server-side (`avatar_service.validate_avatar_url`); no file uploads, no Pillow. Admin edit forms preview a pasted URL instantly, and a blank field removes the image
- **Search & filters:** By title, genre, category, language, country
- **Slug redirects:** Old slugs redirect to new slugs when titles are renamed

### 2. Secure Vault
- **2–10 watch links per title** (label + URL), minimum enforced at submission
- **Click-to-reveal UI:** Links hidden behind a button, one row per link with "Added by @username"
- **IMDb links are metadata, not downloads:** title pages list only non-IMDb links; with none, they show "No links to show yet" instead of an empty reveal button, and signed-in users always get the suggestion form (`app/templates/components/vault.html`)
- **Moderation queue:** Admin panel at `/admin-panel/vault/` (approve/reject with note)
- **Admin editing:** Movie/series edit forms edit links in place (label + URL per row, tick to remove, add more); `vault.replace_admin_links()` deletes ticked rows, updates the rest, appends new ones
- **Auto-approve flag:** Per-user setting bypasses moderation (trusted contributors)
- **Points reward:** Credited once per approved link with idempotency key `vaultlink:reward:{id}`
- **Title creation:** Submissions create the title as draft, publish on approval (or instant if admin/auto-approve)
- **Default category:** Creating, importing, or contributing a title auto-assigns the `Movies` or `Series` category (created on first use)

### 3. Registration & Access Control
- **Registration modes:** Invite-only (default) or public registration, switchable in admin panel
- **Admin approval queue:** Every new account lands in `/admin-panel/applications/` for review
- **Email verification:** Optional, configurable; referral rewards deferred until verified
- **Contribution gate:** Verified email required when verification is enabled
- **Roles:** User, Editor, Admin, Super Admin
- **Login lockout:** 5 failures → 15-minute lockout (tracked in-memory, per email)

### 4. Points & Reputation System
- **Immutable ledger:** Every transaction logged with idempotency key (retries deduplicated)
- **Operations:** `credit()`, `charge()`, `reserve()`, `release()` in `app/services/points.py`
- **Balance tracking:** `users.points_balance` (active/spendable), `points_reserved` (held on pending invites)
- **Per-link reward:** 25 points per approved file/stream vault link (IMDb links earn 0)
- **Title bonus:** 50 points when a submitted movie/series is approved and published (once per title)
- **Referral reward:** Configurable, paid to the inviter only after the invitee verifies email
- **Costs:** Sending invites (1000), changing display name (configurable, 0 = free)
- **Leaderboard:** All roles visible, sorted by active `points_balance` (spending affects rank)
- **Levels:** Newcomer (0), Contributor (250), Expert (1,000), Master (5,000), Legend (20,000), Mythic (100,000) — from current balance
- **History page:** `/points/` shows every add/deduction with reason, note, and running balance

### 5. Community & Social Features
- **Ratings system:** 10-100 scale (any integer value), auto-approved, users can update their rating
- **Community rating:** Average of all user ratings, displayed in header with 🍿 icon and vote count
- **Rating modal:** Click-to-open modal with rating slider and list of all user ratings with progress bars
- **User rating persistence:** Slider defaults to user's existing rating (not 50)
- **Comments:** Paginated display (20 visible, "Show more" button for additional comments)
- **Comment moderation:** Admin approval queue with hide/delete actions
- **Favorites & watchlist** for movies/series
- **Public member profiles** with contribution history and points
- **Avatars:** External HTTPS image URL (custom / Gravatar / DiceBear), validated on save with a fallback chain
- **Editable display name** (free or point-charged per settings)
- **Invitations:** Members spend points to invite others, earn reward when invitee verifies
- **Friends system:** Send/accept/reject friend requests, block/unblock users, friends-only privacy mode
- **Real-time messaging:** Server-Sent Events (one `/api/events/stream` per tab) + HTTP REST for mutations — typing indicators, read receipts, live badge updates, `Last-Event-ID` replay via the `MessageEvent` outbox
- **Message privacy:** Everyone/friends-only/nobody modes; block overrides all permissions
- **Member directory:** Paginated member list with search, online status, friend/block state badges
- **Notifications:** Friend requests, friend accepts, new messages — bell icon with unread count

### 6. Admin Panel (`/admin-panel/`)
- **Dashboard:** Content, user, and pending-work stat cards
- **System settings:** One unified page (`/admin-panel/settings/`) for:
  - Site name, base URL, registration mode, verification requirement
  - Minimum password length (enforced at registration and password change)
  - All points values (vault link reward, title approval bonus, invite cost, verified referral, name-change cost, invite expiry)
  - Full SMTP configuration (host, port, username, password, use_ssl, from-address, from-name, support-email)
  - Test-email action and queue/failure stats
- **Content management:** Movies, series, seasons, episodes with IMDb import
- **Taxonomy management:** Genres, categories, languages, countries (CRUD, sort order, activation)
- **User management:** Role changes, activation, auto-approve toggle
- **Moderation queues:** Applications, vault links, contributions, reviews, comments
- **Social moderation:** Message and user reports at `/admin-panel/social/reports/`
- **Mail log:** Sent/failed/pending emails with last error
- **Audit log:** Immutable log of every admin action (actor, action, target, detail)
- **Analytics:** View counts per title, visitor tracking with bot filtering
- **System information:** Version, build/commit details, environment, deployment info (`/admin-panel/system/`, super admin)

### 7. Email System
- **Background worker:** Async task draining DB-backed outbox (`email_outbox` table) in batches of 10
- **Claiming:** `FOR UPDATE SKIP LOCKED` on PostgreSQL, status flip on SQLite
- **Retry with backoff:** 1, 2, then 4 minutes; max attempts from `MOVIEHUB_EMAIL_MAX_RETRIES` (default 3); recipient refusals fail permanently; stale `processing` jobs re-queued after 10 minutes
- **Templates:** Verification, invitation, password reset, password changed, test email (Jinja2 HTML + optional TXT)
- **Deduplication:** `dedupe_key` prevents duplicate sends
- **SMTP config:** Stored in `site_settings` table, applied live (no restart needed)
- **Queue inspection:** `/admin-panel/email/log/` shows sent/failed/pending with errors

### 8. Settings That Apply Immediately
Values saved in `/admin-panel/settings/` persist in `site_settings`, hydrate the `Settings` singleton at startup (`apply_stored()`), and are pushed onto the running process on save (`apply_live()`) for the keys mapped in `_LIVE`:
- Site name and base URL
- Minimum password length
- Points per vault link, title approval, invite cost, verified referral, name change, invite expiry
- All rate limits: every scoped policy (`rate_limit:<scope>` in `site_settings`) and the general default (`rate_limit_default`) — editable live at `/admin-panel/settings/` → Rate limiting, applied on the next request; the decorator value is only the fallback default
- All SMTP values (host, port, username, password, use_ssl, from-address, from-name, support-email, mail-enabled)

Registration mode and the verification requirement are stored in the table and read where needed (the register page and the application-approval flow).

**Env-only settings** (require restart, not in admin panel):
- `ENVIRONMENT`, `SECRET_KEY`, `DATABASE_URL`, `TIMEZONE`, password max length
- `SMTP_USE_TLS`, `SMTP_TIMEOUT`
- Token lifetimes (`PASSWORD_RESET_TOKEN_EXPIRE_MINUTES`, `EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS`)
- Email delivery (`EMAIL_MAX_RETRIES`, `EMAIL_WORKER_INTERVAL_SECONDS`, `RESEND_VERIFICATION_COOLDOWN_SECONDS`)
- All `TURNSTILE_*` values
- Rate-limit infra: `MOVIEHUB_RATE_LIMIT_ENABLED`, `MOVIEHUB_RATE_LIMIT_STORAGE_URI`, `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`, `MOVIEHUB_RATE_LIMIT_STRATEGY` (`MOVIEHUB_RATE_LIMIT_DEFAULT` is the first-boot default only — the panel's `rate_limit_default` wins once saved)

---

## Development Guidelines

### Code Style
- **Async everywhere:** All DB queries use `async with SessionLocal()`, all routes are `async def`
- **Type hints:** Pydantic v2 for settings/schemas, SQLAlchemy `Mapped[type]` for model columns
- **Naming:** `snake_case` for functions/variables, `PascalCase` for models/enums
- **Imports:** Grouped (stdlib, third-party, app), sorted alphabetically within groups
- **Line length:** ~120 chars convention (no ruff config or dependency)
- **No sync blocking:** Never `requests.get()` or `psycopg2` in routes; use `asyncio.to_thread()` for unavoidable sync code (e.g. IMDb scraper)

### Database Rules
- **Migrations only:** Schema changes go through Alembic (`uv run alembic -c app/alembic.ini revision --autogenerate -m "description"`), never `Base.metadata.create_all()` in production
- **Async sessions:** `get_session()` dependency auto-commits on success, rolls back on exception
- **IDs:** 32-char hex UUIDs (lowercase, no hyphens) via `uuid.uuid4().hex`
- **Timestamps:** Naive UTC in DB, `local_dt` Jinja filter converts to display timezone (`MOVIEHUB_TIMEZONE`, IANA name via `zoneinfo`)
- **Foreign keys:** CASCADE or SET NULL as appropriate, indexes on every FK
- **No soft deletes:** Use FKs with appropriate ON DELETE behavior

### Security Requirements
- **CSRF required:** Every POST must call `check_csrf(request, csrf_token)` (dependency enforces this)
- **Role gates:** Admin routes use `require_roles(Role.ADMIN)` or `Role.SUPER_ADMIN` dependency
- **Password rules:** Min length configurable (default 12), max 128, enforced by `password_problem()` in `app/core/security.py`
- **Login lockout:** 5 failures → 15min lockout (tracked in-memory via `login_locked()`, per email)
- **Bot protection:** Cloudflare Turnstile on login, register, forgot-password, and resend-verification. Verified server-side in `app/core/turnstile.py` against success, action, and hostname. Fails closed. Skipped when `MOVIEHUB_TURNSTILE_SECRET_KEY` is blank.
- **Rate limiting:** slowapi, one `Limiter` in `app/core/ratelimit.py`. Policies are `@limit(...)` decorators on routes; never build a per-router limiter. Key on the session user id for authenticated actions, client IP for anonymous. Every scoped policy and the general default are editable from `/admin-panel/settings/` → Rate limiting (stored in `site_settings` as `rate_limit:<scope>` / `rate_limit_default`, applied live without a restart). `X-Forwarded-For` / `X-Real-IP` are trusted **only** when the socket peer is listed in `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`. 429s render `errors/429.html` for browsers and JSON for `/api/`, carry `Retry-After`, and the message ends with the real wait (e.g. "Try again in 53 seconds."). `/api/events/stream`, `/healthz`, and static files are exempt. Tests run with the limiter off; `tests/test_rate_limit.py` turns it on and resets storage and policies.
- **Session security:** HttpOnly, SameSite=Lax, HTTPS-only in production, 14-day max age
- **Secrets:** Never commit `.env`; use `MOVIEHUB_SECRET_KEY` from env (startup fails outside `test` if unchanged from dev placeholder). The Turnstile secret is server-only and goes in `.env`/deployment secrets, never in source.
- **User input:** Always escaped in templates (Jinja autoescape on), validated in routes (Pydantic, SQLAlchemy filters)
- **CSP:** Allows the Tailwind/HTMX CDNs, `challenges.cloudflare.com` for Turnstile, and `unsafe-inline` (templates use inline scripts/handlers)

### Testing Strategy
- **Integration-first:** Use `TestClient`, hit real routes, temp SQLite DB per test
- **Seed helpers:** `_seed_user()`, `_seed_movie()`, etc. in `tests/conftest.py`
- **No internal mocks:** Only external services (IMDb scraper) are stubbed
- **Regression tests:** Every bug fix gets a test that would have caught it
- **Run before commit:** `uv run pytest -q` (301 tests in ~108s)
- **Coverage:** No coverage gate configured; `pytest-cov` is not a project dependency

### Points System Rules
- **Idempotency required:** Every transaction needs a unique `idempotency_key` (retries deduplicated by DB unique constraint)
- **Ledger immutable:** No UPDATE/DELETE on `points_ledger`, corrections are new credit/charge rows
- **Balance tracking:** `users.points_balance` (active/spendable), `points_reserved` (held on pending invites)
- **Operations in `app/services/points.py`:**
  - `credit(user, amount, reason, key)` — add points, log entry
  - `charge(user, amount, reason, key)` — subtract, fail if balance insufficient
  - `reserve(user, amount, key)` — hold points (invites), released or forfeited later
  - `release(user, amount, key)` — convert reserved → available

### Vault System Rules
- **Minimum 2 links:** Submissions with 0 or 1 link rejected in `/contribute/` form validation
- **IMDb links are not download links:** filtered out of the click-to-reveal list (`kind != 'imdb'`); no real links → "No links to show yet" + suggestion form for signed-in users
- **Auto-approve bypass:** Users with `can_auto_approve=True` → instant publish + approved links + points credited immediately
- **Points reward:** Credited on approval with idempotency key `vaultlink:reward:{id}`, configurable amount in settings
- **Title creation:** Submission with IMDb URL creates Movie/Series as draft (or published if admin/auto-approve), scrapes metadata via `enrich_title()`; defaults to the `Movies`/`Series` category
- **Admin edits:** `vault.replace_admin_links()` reconciles form rows by hidden id — blank URL removes the link, rows with blank ids are appended as new links

### Admin Settings Rules
- **One place for everything:** `/admin-panel/settings/` holds site name, base URL, registration mode, verification, password length, all points values, all SMTP config
- **Live changes:** Saved values hydrate the `Settings` singleton at startup (`apply_stored()`) and on save (`apply_live()`) for the `_LIVE` keys
- **DB persistence:** `site_settings` table, `get_value()` / `set_value()` / `stored_overrides()` / `apply_live()` in `app/services/site_settings.py`
- **Template globals:** `site_name` global refreshed on save so rename shows immediately (`app/routers/admin/settings.py`)

---

## Common Tasks

### Create a new migration
```bash
uv run alembic -c app/alembic.ini revision --autogenerate -m "add users.bio column"
# Edit the generated file in app/migrations/versions/
uv run alembic -c app/alembic.ini upgrade head
```

### Add a new admin route
1. Create router in `app/routers/admin/new_feature.py` with `APIRouter(include_in_schema=False, prefix="/admin-panel/new-feature")`
2. Add `require_roles(Role.SUPER_ADMIN)` or `Role.ADMIN` dependency to routes
3. Register in `app/main.py`: `app.include_router(new_feature.router)`
4. Add sidebar link in `app/templates/admin/partials/sidebar.html`
5. Add tests in `tests/test_admin_new_feature.py`
6. Run tests: `uv run pytest tests/test_admin_new_feature.py -q`

### Add a new setting to the admin panel
1. Add key constant in `app/services/site_settings.py` (e.g. `POINTS_PER_X = "points_per_x"`)
2. Add to `_LIVE` dict if it needs to hydrate the `Settings` singleton, and `_BOOL_KEYS` or `_INT_KEYS` if applicable
3. Add field to `app/templates/admin/settings.html` form in the appropriate section
4. Add to `app/routers/admin/settings.py` GET handler (render) and POST handler (save with clamping)
5. Add test in `tests/test_auth.py::test_settings_save_applies_values_live`

### Add a new email template
1. Create `app/templates/emails/template_name.html` and `.txt` (Jinja2)
2. `render_email()` reads `base_url`, `site_name`, and `now` into context automatically; pass extra values via `template_data`
3. Queue email in a route transaction: `await enqueue_email(session, recipient=..., subject=..., template_name="template_name", template_data={...})`
4. Test: visit `/admin-panel/settings/`, send a test email to verify SMTP works

### Import IMDb metadata
```bash
# CLI (admin script)
uv run python -m app.scripts.import_imdb "https://www.imdb.com/title/tt1234567/"

# Or via admin panel
# Navigate to /admin-panel/movies/ → "Import from IMDb" → paste URL → submit
```

### Manual points adjustment
```bash
uv run python -m app.scripts.add_points user@example.com 500 "manual adjustment for contest win"
```

---

## Environment Variables

All settings use `MOVIEHUB_*` prefix. See `.env.example` for full list with inline comments.

**Required:**
- `MOVIEHUB_SECRET_KEY` — 32+ char secret (generates session keys, startup enforces outside `test`)
- `MOVIEHUB_DATABASE_URL` — PostgreSQL or SQLite URL

**Common:**
- `MOVIEHUB_ENVIRONMENT` — `development` / `test` / `production`
- `MOVIEHUB_SITE_NAME` — Site name (also editable in admin panel)
- `MOVIEHUB_APP_BASE_URL` — Base URL for email links (never derived from request Host header)
- `MOVIEHUB_TIMEZONE` — Display timezone (IANA name, e.g. `Asia/Dhaka`; DB stores UTC)
- `MOVIEHUB_REGISTRATION_MODE` — `invite_only` / `public`
- `MOVIEHUB_REQUIRE_EMAIL_VERIFICATION` — `true` / `false`
- `MOVIEHUB_MAIL_ENABLED` — `true` / `false`
- `MOVIEHUB_SMTP_HOST`, `MOVIEHUB_SMTP_PORT`, `MOVIEHUB_SMTP_USERNAME`, `MOVIEHUB_SMTP_PASSWORD`
- `MOVIEHUB_SMTP_USE_TLS` (STARTTLS, port 587) / `MOVIEHUB_SMTP_USE_SSL` (SSL, port 465) / `MOVIEHUB_SMTP_TIMEOUT`
- `MOVIEHUB_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES` (30) / `MOVIEHUB_EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS` (24)
- `MOVIEHUB_EMAIL_MAX_RETRIES` (3) / `MOVIEHUB_EMAIL_WORKER_INTERVAL_SECONDS` (10)
- `MOVIEHUB_RESEND_VERIFICATION_COOLDOWN_SECONDS` (60)
- `MOVIEHUB_POINTS_PER_VAULT_LINK` (25) / `MOVIEHUB_POINTS_PER_APPROVED_TITLE` (50) / `MOVIEHUB_POINTS_PER_INVITED_MEMBER` (1000) / `MOVIEHUB_POINTS_PER_VERIFIED_REFERRAL` (0) / `MOVIEHUB_POINTS_PER_NAME_CHANGE` (0) / `MOVIEHUB_INVITATION_EXPIRY_HOURS` (72)
- `MOVIEHUB_TURNSTILE_SITE_KEY` — public site key (safe to commit); empty disables the widget
- `MOVIEHUB_TURNSTILE_SECRET_KEY` — server-only secret; empty skips verification
- `MOVIEHUB_TURNSTILE_HOSTNAME` — exact hostname Cloudflare must report (e.g. `moviehub.of.to`); blank derives from `APP_BASE_URL`
- `MOVIEHUB_RATE_LIMIT_ENABLED` (true) / `MOVIEHUB_RATE_LIMIT_DEFAULT` (120/minute) / `MOVIEHUB_RATE_LIMIT_STORAGE_URI` (memory://) / `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES` (blank) / `MOVIEHUB_RATE_LIMIT_STRATEGY` (fixed-window)

**Panel-editable subset:** Site name, base URL, registration mode, verification, password length, all points values, all rate limits (per-scope + default, stored as `rate_limit:<scope>` / `rate_limit_default`), SMTP config (except USE_TLS and TIMEOUT)

**Env-only (require restart, not in panel):** `ENVIRONMENT`, `SECRET_KEY`, `DATABASE_URL`, `TIMEZONE`, password max length, `SMTP_USE_TLS`, `SMTP_TIMEOUT`, token lifetimes, email retry/interval, resend cooldown, all `TURNSTILE_*` values, and rate-limit infra (`RATE_LIMIT_ENABLED`, `RATE_LIMIT_STORAGE_URI`, `RATE_LIMIT_TRUSTED_PROXIES`, `RATE_LIMIT_STRATEGY`; `RATE_LIMIT_DEFAULT` only seeds the first boot)

---

## Known Issues & Limitations

| Issue | Impact | Workaround / Path Forward |
|-------|--------|---------------------------|
| **Real-time chat is single-process** | SSE dispatcher is in-process; `--workers > 1` splits users across processes and live events won't cross them | Run one app process for real-time, or add Redis Pub/Sub for the dispatcher |
| **Email worker runs per process** | Extra polling with `--workers > 1` (duplicates are prevented by `SKIP LOCKED` on PostgreSQL) | Run one app process |
| **Login lockout is in-memory** | Resets on restart and is per process | Shared store if that matters |
| **IMDb scraper uses curl-cffi** | Cloudflare changes can break imports | Falls back to manual fields; consider TMDB API as alternative |
| **CSP allows `unsafe-inline`** | Templates use inline `<script>` and `onclick=` | Move JS to external files for stricter CSP |
| **Tailwind/HTMX from CDN** | Runtime third-party dependency | Compile Tailwind standalone, vendor HTMX with SRI hash for production |
| **SMTP password plaintext in DB** | Database readers can see it (admin-only table) | Keep password in `.env`, leave panel field blank |
| **No page cache** | DB-bound latency under load | Add Redis when metrics justify (page load >2s, DB queries slow) |
| **Rate-limit counters are in-process** | `memory://` resets on restart and each worker keeps its own buckets, so limits multiply with `--workers > 1` | Set `MOVIEHUB_RATE_LIMIT_STORAGE_URI=redis://…` before scaling out; no code change |
| **Session-based auth only** | No token API for mobile/native clients | Add JWT layer if mobile app is built |
| **No JSON-LD** | Richer search results not available | Add schema.org Movie/TVSeries markup |

---

## Documentation

Comprehensive docs in `docs/`:

| File | Purpose |
|------|---------|
| **PRD.md** | Product requirements, features, user flows, success metrics, out-of-scope |
| **ARCHITECTURE.md** | Stack decisions, layout, auth, security headers, deployment considerations, social system |
| **DATABASE_SCHEMA.md** | 46 tables with columns, indexes, FKs, migration history, conventions, social schema |
| **DESIGN_SYSTEM.md** | Colors, typography, spacing, components (buttons, cards, forms), accessibility |
| **IMPLEMENTATION_PLAN.md** | 12 build phases with deliverables, test counts, migration order, decision log |
| **TESTING.md** | Test strategy (integration-first), fixtures, patterns, coverage, debugging, CI, social tests |
| **DEPLOYMENT.md** | Production setup, Docker, nginx, systemd, email worker caveat, security checklist |
| **PROJECT_COMPLETE.md** | Build status, all phases complete, known gaps, final statistics |

---

## Contributing

1. Fork the repo
2. Create a feature branch (`git checkout -b feature/name`)
3. Write tests first (TDD where possible)
4. Run tests (`uv run pytest -q`)
5. Commit with descriptive message (Conventional Commits preferred)
6. Push and open a PR

**Before submitting:**
- All tests pass (`uv run pytest -q`)
- No secrets in commits (`.env` is gitignored)

---

## Production Deployment Checklist

See `docs/DEPLOYMENT.md` for detailed steps. Quick checklist:

- [ ] Set `MOVIEHUB_ENVIRONMENT=production`
- [ ] Generate strong `MOVIEHUB_SECRET_KEY` (48+ chars)
- [ ] Use PostgreSQL (`MOVIEHUB_DATABASE_URL=postgresql+asyncpg://...`)
- [ ] Run migrations (`uv run alembic -c app/alembic.ini upgrade head`)
- [ ] Create super admin (`uv run python -m app.scripts.create_admin`)
- [ ] Set up reverse proxy (Caddy, Nginx) for HTTPS
- [ ] Configure SMTP in admin panel (optional but recommended)
- [ ] Set up monitoring (Sentry, health check endpoint `/healthz`)
- [ ] Configure backups (daily PostgreSQL dump to S3 or similar)
- [ ] Compile Tailwind and vendor HTMX with SRI hashes (optional, for stricter CSP)
- [ ] Run with **one app process** until the SSE dispatcher and email worker are multi-process safe

---

## Support & Resources

- **Issues:** File via GitHub Issues
- **Discussions:** GitHub Discussions tab
- **FastAPI docs:** https://fastapi.tiangolo.com/
- **SQLAlchemy 2.0 docs:** https://docs.sqlalchemy.org/en/20/
- **Alembic docs:** https://alembic.sqlalchemy.org/
- **Tailwind CSS docs:** https://tailwindcss.com/docs
- **HTMX docs:** https://htmx.org/docs

---

**Last updated:** December 2026
**Version:** 0.0.1
**License:** MIT (or choose your own — update LICENSE file)

<!-- graphify-rules-start (managed by `graphify init`) -->
## Use Graphify before grep

This repository is indexed by Graphify: a code graph over its call, dependency, and test structure. Before reaching for grep or reading files, use the Graphify graph outputs in `graphify-out/` (or the Graphify MCP tools your client lists) for what the graph knows and a text search does not:

- find where a symbol, function, or class is defined (instead of grepping for it)
- understand how something works, or where a behavior is handled
- find who calls a function, or what it calls
- see what a change affects (its blast radius) and which tests cover it
- map a file's dependencies and dependents

Fall back to grep or file reads only for what the graph does not model: literal string or comment matches, non-indexed files, or reading a file you have already located. If the graph seems stale, re-run `/graphify --update` to refresh it from `graphify-out/manifest.json`.
<!-- graphify-rules-end -->
