# MovieHub

A community-driven movie and TV series discovery platform with content moderation, secure vault links, and a points-based reputation system. Built with FastAPI, Jinja2 SSR, and SQLAlchemy async.

**Status:** Production-ready | **Tests:** 224/224 passing | **Migration head:** `e2d4c8f7a1b3e5d9`

---

## Quick Start

```bash
# Install dependencies
uv sync

# Set up environment
cp .env.example .env
# Edit .env: set DATABASE_URL, SECRET_KEY, SMTP credentials

# Run migrations
uv run alembic upgrade head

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
| **Email** | aiosmtplib + background worker | Retry with exponential backoff, DB-backed outbox |
| **Testing** | pytest, integration-first | 224 tests (~47s), ~85% coverage, temp SQLite per test |

**Key architectural choices:**
- **Async everywhere:** No sync DB calls, no thread pools
- **No build step:** Tailwind/HTMX from CDN, Jinja2 renders server-side
- **Migrations only:** Schema changes via Alembic, never `create_all()` in production
- **Integration tests:** Real routes, real DB (temp SQLite), no internal mocks

---

## Project Structure

```
botweb/
├── app/
│   ├── core/              Config (Settings), database (async engine), templating (Jinja2), security (Argon2, CSRF)
│   ├── models/            SQLAlchemy models (users, catalog, community, vault, email, tokens, analytics, audit, settings, social)
│   ├── services/          Business logic (points ledger, invitations, vault, email worker, site_settings, media uploads)
│   ├── routers/           HTTP routes grouped by audience:
│   │   ├── public/        Home, catalog (movies/series), search, person detail
│   │   ├── auth/          Login, register, profile, password reset, email verification
│   │   ├── member/        Contribute, invites, favorites, watchlist, reviews
│   │   ├── community/     Leaderboard, public profiles, members, friends, messages, notifications, chat
│   │   └── admin/         Dashboard, settings, movies, series, taxonomies, users, vault, moderation, audit, analytics, social
│   ├── dependencies/      FastAPI dependencies (get_current_user, require_roles, CSRF helpers)
│   └── scripts/           CLI tools (create_admin, import_imdb, add_points)
├── templates/             Jinja2 HTML (77 templates: public, auth, member, community, messaging, admin, emails, components, macros)
├── static/                Minimal CSS overrides (Tailwind does the rest)
├── migrations/            Alembic async migrations (head e2d4c8f7a1b3e5d9, 21 revisions)
├── tests/                 pytest (224 tests across 23 files)
├── docs/                  PRD, ARCHITECTURE, DATABASE_SCHEMA, DESIGN_SYSTEM, IMPLEMENTATION_PLAN, TESTING, DEPLOYMENT, PROJECT_COMPLETE
├── .env.example           All MOVIEHUB_* env vars documented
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
- **IMDb import:** Scrapes metadata via curl-cffi, falls back to manual entry
- **Poster & backdrop uploads:** Pillow for processing, size cap at 10 MiB (configurable)
- **Search & filters:** By title, genre, category, language, country
- **Slug redirects:** Old slugs redirect to new slugs when titles are renamed

### 2. Secure Vault
- **2–10 watch links per title** (label + URL), minimum enforced at submission
- **Click-to-reveal UI:** Links hidden behind a button, one row per link with "Added by @username"
- **Moderation queue:** Admin panel at `/admin-panel/vault/` (approve/reject with note)
- **Auto-approve flag:** Per-user setting bypasses moderation (trusted contributors)
- **Points reward:** Credited once per approved link with idempotency key `vaultlink:reward:{id}`
- **Title creation:** Submissions create the title as draft, publish on approval (or instant if admin/auto-approve)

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
  - All points values (contribution reward, invite cost, name-change cost, invite expiry)
  - Full SMTP configuration (host, port, username, password, use_ssl, from-address, from-name, support-email)
  - Test-email action and queue/failure stats
- **Content management:** Movies, series, seasons, episodes with IMDb import
- **Taxonomy management:** Genres, categories, languages, countries (CRUD, sort order, activation)
- **User management:** Role changes, activation, auto-approve toggle
- **Moderation queues:** Applications, vault links, contributions, reviews, comments
- **Mail log:** Sent/failed/pending emails with last error
- **Audit log:** Immutable log of every admin action (actor, action, target, detail)
- **Analytics:** View counts per title, visitor tracking with bot filtering

### 7. Email System
- **Background worker:** Async task draining DB-backed outbox (`email_outbox` table)
- **Retry with backoff:** Exponential (10s, 30s, 90s, 270s, 810s), max 5 attempts
- **Templates:** Verification, invitation, password reset, test email (Jinja2 HTML+text)
- **Deduplication:** `dedupe_key` prevents duplicate sends
- **SMTP config:** Stored in `site_settings` table, applied live (no restart needed)
- **Queue inspection:** `/admin-panel/email/log/` shows sent/failed/pending with errors

### 8. Settings That Apply Immediately
All settings in `/admin-panel/settings/` are stored in the `site_settings` table, hydrated at startup, and pushed onto the running process on save (no restart required):
- Site name and base URL
- Registration mode and verification requirement
- Minimum password length
- Points per vault link (25), title approval (50), verified referral (0), name change (0), invite cost (1000), invite expiry
- All SMTP values (host, port, username, password, use_ssl, from-address, from-name, support-email, mail-enabled)

**Env-only settings** (require restart, not in admin panel):
- `ENVIRONMENT`, `SECRET_KEY`, `DATABASE_URL`, `TIMEZONE`, `UPLOADS_DIR`, `MAX_UPLOAD_BYTES`
- `SMTP_USE_TLS`, `SMTP_TIMEOUT`
- Token lifetimes (`PASSWORD_RESET_TOKEN_EXPIRE_MINUTES`, `EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS`)
- Email delivery (`EMAIL_MAX_RETRIES`, `EMAIL_WORKER_INTERVAL_SECONDS`)

---

## Development Guidelines

### Code Style
- **Async everywhere:** All DB queries use `async with SessionLocal()`, all routes are `async def`
- **Type hints:** Pydantic v2 for settings/schemas, SQLAlchemy `Mapped[type]` for model columns
- **Naming:** `snake_case` for functions/variables, `PascalCase` for models/enums
- **Imports:** Grouped (stdlib, third-party, app), sorted alphabetically within groups
- **Line length:** 120 chars (ruff default)
- **No sync blocking:** Never `requests.get()` or `psycopg2` in routes; use `asyncio.to_thread()` for unavoidable sync code (e.g. IMDb scraper)

### Database Rules
- **Migrations only:** Schema changes go through Alembic (`alembic revision --autogenerate -m "description"`), never `Base.metadata.create_all()` in production
- **Async sessions:** `get_session()` dependency auto-commits on success, rolls back on exception
- **IDs:** 32-char hex UUIDs (lowercase, no hyphens) via `uuid.uuid4().hex`
- **Timestamps:** Naive UTC in DB, `local_dt` Jinja filter converts to display timezone (`MOVIEHUB_TIMEZONE`)
- **Foreign keys:** CASCADE or SET NULL as appropriate, indexes on every FK
- **No soft deletes:** Use FKs with appropriate ON DELETE behavior

### Security Requirements
- **CSRF required:** Every POST must call `check_csrf(request, csrf_token)` (dependency enforces this)
- **Role gates:** Admin routes use `require_roles(Role.ADMIN)` or `Role.SUPER_ADMIN` dependency
- **Password rules:** Min length configurable (default 12), max 128, enforced by `password_problem()` in `app/core/security.py`
- **Login lockout:** 5 failures → 15min lockout (tracked in-memory via `login_locked()`, per email)
- **Bot protection:** Cloudflare Turnstile on login, register, forgot-password, and resend-verification. Verified server-side in `app/core/turnstile.py` against success, action, and hostname. Fails closed. Skipped when `MOVIEHUB_TURNSTILE_SECRET_KEY` is blank.
- **Session security:** HttpOnly, SameSite=Lax, HTTPS-only in production, 14-day max age
- **Secrets:** Never commit `.env`; use `MOVIEHUB_SECRET_KEY` from env (startup fails in production if unchanged from dev placeholder). The Turnstile secret is server-only and goes in `.env`/deployment secrets, never in source.
- **User input:** Always escaped in templates (Jinja autoescape on), validated in routes (Pydantic, SQLAlchemy filters)
- **CSP:** Allows `challenges.cloudflare.com` for script, connect, and frame so Turnstile can load

### Testing Strategy
- **Integration-first:** Use `TestClient`, hit real routes, temp SQLite DB per test
- **Seed helpers:** `_seed_user()`, `_seed_movie()`, etc. in `tests/conftest.py`
- **No internal mocks:** Only external services (IMDb scraper) are stubbed
- **Regression tests:** Every bug fix gets a test that would have caught it
- **Run before commit:** `uv run pytest -q` (224 tests in ~47s)
- **Coverage target:** 85%+ (current: ~85%)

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
- **Auto-approve bypass:** Users with `can_auto_approve=True` → instant publish + approved links + points credited immediately
- **Points reward:** Credited on approval with idempotency key `vaultlink:reward:{id}`, configurable amount in settings
- **Title creation:** Submission with IMDb URL creates Movie/Series as draft (or published if admin/auto-approve), scrapes metadata via `import_imdb.scrape()`

### Admin Settings Rules
- **One place for everything:** `/admin-panel/settings/` holds site name, base URL, registration mode, verification, password length, all points values, all SMTP config
- **Live changes:** Saved values hydrate the `Settings` singleton at startup (`apply_stored()`) and on save (`apply_live()`) — no restart needed
- **DB persistence:** `site_settings` table, `get_value()` / `set_value()` / `stored_overrides()` / `apply_live()` in `app/services/site_settings.py`
- **Template globals:** `site_name` global refreshed on save so rename shows immediately (line 151 of `app/routers/admin/settings.py`)

---

## Common Tasks

### Create a new migration
```bash
uv run alembic revision --autogenerate -m "add users.bio column"
# Edit the generated file in migrations/versions/
uv run alembic upgrade head
```

### Add a new admin route
1. Create router in `app/routers/admin/new_feature.py`
2. Add `require_roles(Role.SUPER_ADMIN)` or `Role.ADMIN` dependency to routes
3. Register in `app/main.py`: `app.include_router(new_feature.router)`
4. Add sidebar link in `templates/admin/partials/sidebar.html`
5. Add tests in `tests/test_admin_new_feature.py`
6. Run tests: `uv run pytest tests/test_admin_new_feature.py -q`

### Add a new setting to the admin panel
1. Add key constant in `app/services/site_settings.py` (e.g. `POINTS_PER_X = "points_per_x"`)
2. Add to `_LIVE` dict if it needs to hydrate `Settings` singleton, and `_BOOL_KEYS` or `_INT_KEYS` if applicable
3. Add field to `templates/admin/settings.html` form in the appropriate section
4. Add to `app/routers/admin/settings.py` GET handler (render) and POST handler (save with clamping)
5. Add test in `tests/test_auth.py::test_settings_save_applies_values_live`

### Add a new email template
1. Create `templates/emails/template_name.html` (Jinja2, HTML + text)
2. Add context dict case in `app/services/email.py::render_email()`
3. Queue email: `await send_message(recipient, subject, html, text)`
4. Test: visit `/admin-panel/settings/`, send test email to verify SMTP works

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
- `MOVIEHUB_SECRET_KEY` — 32+ char secret (generates session keys, startup enforces in production)
- `MOVIEHUB_DATABASE_URL` — PostgreSQL or SQLite URL

**Common:**
- `MOVIEHUB_ENVIRONMENT` — `development` / `test` / `production`
- `MOVIEHUB_SITE_NAME` — Site name (also editable in admin panel)
- `MOVIEHUB_APP_BASE_URL` — Base URL for email links (never derived from request Host header)
- `MOVIEHUB_TIMEZONE` — Display timezone (pytz name, e.g. `Asia/Dhaka`; DB stores UTC)
- `MOVIEHUB_REGISTRATION_MODE` — `invite_only` / `public`
- `MOVIEHUB_REQUIRE_EMAIL_VERIFICATION` — `true` / `false`
- `MOVIEHUB_MAIL_ENABLED` — `true` / `false`
- `MOVIEHUB_SMTP_HOST`, `MOVIEHUB_SMTP_PORT`, `MOVIEHUB_SMTP_USERNAME`, `MOVIEHUB_SMTP_PASSWORD`
- `MOVIEHUB_SMTP_USE_TLS` (STARTTLS, port 587) / `MOVIEHUB_SMTP_USE_SSL` (SSL, port 465) / `MOVIEHUB_SMTP_TIMEOUT`
- `MOVIEHUB_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES` (30) / `MOVIEHUB_EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS` (24)
- `MOVIEHUB_EMAIL_MAX_RETRIES` (3) / `MOVIEHUB_EMAIL_WORKER_INTERVAL_SECONDS` (10)
- `MOVIEHUB_RESEND_VERIFICATION_COOLDOWN_SECONDS` (60)
- `MOVIEHUB_TURNSTILE_SITE_KEY` — public site key (safe to commit); empty disables the widget
- `MOVIEHUB_TURNSTILE_SECRET_KEY` — server-only secret; empty skips verification
- `MOVIEHUB_TURNSTILE_HOSTNAME` — exact hostname Cloudflare must report (e.g. `moviehub.of.to`); blank derives from `APP_BASE_URL`

**Panel-editable subset:** Site name, base URL, registration mode, verification, password length, all points values, SMTP config (except USE_TLS and TIMEOUT)

**Env-only (require restart, not in panel):** `ENVIRONMENT`, `SECRET_KEY`, `DATABASE_URL`, `TIMEZONE`, `UPLOADS_DIR`, `MAX_UPLOAD_BYTES`, `SMTP_USE_TLS`, `SMTP_TIMEOUT`, token lifetimes, email retry/interval, all `TURNSTILE_*` values

---

## Known Issues & Limitations

| Issue | Impact | Workaround / Path Forward |
|-------|--------|---------------------------|
| **Real-time chat is single-process** | SSE dispatcher is in-process; `--workers > 1` splits users across processes and live events won't cross them | Run one app process for real-time, or add Redis Pub/Sub for the dispatcher |
| **Email worker runs per process** | Duplicate sends with `--workers > 1` | Run one app process (default guidance), or add `SELECT … FOR UPDATE SKIP LOCKED` |
| **IMDb scraper uses curl-cffi** | Cloudflare changes can break imports | Falls back to manual fields; consider TMDB API as alternative |
| **CSP allows `unsafe-inline`** | Templates use inline `<script>` and `onclick=` | Move JS to external files for stricter CSP |
| **Tailwind/HTMX from CDN** | Runtime third-party dependency | Compile Tailwind standalone, vendor HTMX with SRI hash for production |
| **SMTP password plaintext in DB** | Database readers can see it (admin-only table) | Keep password in `.env`, leave panel field blank |
| **No page cache** | DB-bound latency under load | Add Redis when metrics justify (page load >2s, DB queries slow) |
| **Session-based auth only** | No token API for mobile/native clients | Add JWT layer if mobile app is built |
| **No JSON-LD** | Richer search results not available | Add schema.org Movie/TVSeries markup |

---

## Documentation

Comprehensive docs in `docs/`:

| File | Purpose |
|------|---------|
| **PRD.md** | Product requirements, features, user flows, success metrics, out-of-scope |
| **ARCHITECTURE.md** | Stack decisions, layout, auth, security headers, deployment considerations, social system |
| **DATABASE_SCHEMA.md** | 38 tables with full DDL, indexes, FKs, migration history, conventions, social schema |
| **DESIGN_SYSTEM.md** | Colors, typography, spacing, components (buttons, cards, forms), accessibility |
| **IMPLEMENTATION_PLAN.md** | 11 build phases with deliverables, test counts, migration order, decision log |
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
- Code formatted with ruff (`uv run ruff format .`)
- No secrets in commits (`.env` is gitignored)

---

## Production Deployment Checklist

See `docs/DEPLOYMENT.md` for detailed steps. Quick checklist:

- [ ] Set `MOVIEHUB_ENVIRONMENT=production`
- [ ] Generate strong `MOVIEHUB_SECRET_KEY` (48+ chars)
- [ ] Use PostgreSQL (`MOVIEHUB_DATABASE_URL=postgresql+asyncpg://...`)
- [ ] Run migrations (`uv run alembic upgrade head`)
- [ ] Create super admin (`uv run python -m app.scripts.create_admin`)
- [ ] Set up reverse proxy (Caddy, Nginx) for HTTPS
- [ ] Configure SMTP in admin panel (optional but recommended)
- [ ] Set up monitoring (Sentry, health check endpoint `/healthz`)
- [ ] Configure backups (daily PostgreSQL dump to S3 or similar)
- [ ] Compile Tailwind and vendor HTMX with SRI hashes (optional, for stricter CSP)
- [ ] Run with **one app process** until email worker coordination is added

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
**Version:** 0.1.0 (pre-production)  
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
