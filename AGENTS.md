# AGENTS.md

Operating guide for AI coding agents working in this repository. `CLAUDE.md`
carries the same project facts for Claude-based tooling; keep the two in sync
when either changes.

## Project

**MovieHub** is a community-driven movie and TV series discovery platform: a
catalog with IMDb metadata import, moderated vault links for watching titles, a
points-based reputation system, invitations, friends, and real-time private
messaging. FastAPI (async) + Jinja2 server-rendered HTML + SQLAlchemy 2.x async;
PostgreSQL in production, SQLite for development and tests.

- **Version:** `0.0.1` (`app/version.py`)
- **Migration head:** `e2d4c8f7a1b3e5d9` (21 revisions)
- **Tests:** 301 in 25 files (`uv run pytest -q`)
- **Python:** 3.12+, dependencies managed with `uv`

## Quick start

```bash
uv sync
cp .env.example .env          # set MOVIEHUB_DATABASE_URL and MOVIEHUB_SECRET_KEY
uv run alembic -c app/alembic.ini upgrade head
uv run python -m app.scripts.create_admin
uv run uvicorn app.main:app --reload
```

Or through the installed console script (`moviehub`):

```bash
uv run moviehub --migrate                  # upgrade head, then serve on 0.0.0.0:8000
uv run moviehub --host 127.0.0.1 --port 8000
```

## Commands

| Task | Command |
|---|---|
| Sync dependencies | `uv sync` |
| Apply migrations | `uv run alembic -c app/alembic.ini upgrade head` (or `uv run moviehub --migrate`) |
| Current head | `uv run alembic -c app/alembic.ini heads` |
| New migration | `uv run alembic -c app/alembic.ini revision --autogenerate -m "description"` |
| Run all tests | `uv run pytest -q` |
| Run one file | `uv run pytest tests/test_vault.py -q` |
| Run one test | `uv run pytest tests/test_auth.py::test_login_success -q` |
| Collect only | `uv run pytest --collect-only -q` |
| Create super admin | `uv run python -m app.scripts.create_admin` |
| Seed taxonomies | `uv run python -m app.scripts.seed_taxonomies` |
| Import IMDb titles | `uv run python -m app.scripts.import_imdb tt6751668` |
| Manual points credit | `uv run python -m app.scripts.add_points user@example.com 100 "reason"` |

## Layout

`app/` is the importable package and owns every runtime resource, so the wheel
carries templates, static files, migrations, and `alembic.ini`.

```
app/
  main.py                 create_app(): middleware, 37 routers, lifespan tasks, 404 handler
  cli.py                  `moviehub` console entry (serve, --migrate)
  version.py              __version__
  alembic.ini             Alembic config; script_location = %(here)s/migrations
  core/                   config, async database, security, templating, events, turnstile, ratelimit (slowapi)
  models/                 SQLAlchemy models (13 modules)
  services/               business logic (20 modules)
  routers/                public · auth · member · community · admin, plus health and seo
  dependencies/           get_current_user, require_roles, CSRF helpers
  scripts/                create_admin, import_imdb (+ imdb_v2), add_points, seed_taxonomies
  migrations/             Alembic env.py and 21 revisions under versions/
  templates/              79 HTML + 6 TXT Jinja2 templates
  static/                 css/app.css, js/chat.js, images/imdb-link.png
tests/                    301 tests in 25 test_*.py files (+ conftest.py, _probe_social_routes.py)
docs/                     PRD, ARCHITECTURE, DATABASE_SCHEMA, DESIGN_SYSTEM,
                          IMPLEMENTATION_PLAN, TESTING, DEPLOYMENT, PROJECT_COMPLETE
```

## Architecture

- **App factory:** `create_app()` in `app/main.py`, exported as `app`. API docs
  (`/docs`, `/openapi.json`) are disabled when `MOVIEHUB_ENVIRONMENT=production`.
- **Async everywhere:** every route and DB query is async. Never use sync DB
  drivers or blocking network calls in a request; wrap unavoidable sync code in
  `asyncio.to_thread()` (the IMDb scraper does this).
- **Two background loops** start in the startup hook and stop in shutdown:
  the email worker (only when mail is enabled and configured) and an hourly SSE
  event-prune task (events are retained for 7 days).
- **Sessions:** Starlette `SessionMiddleware`, HttpOnly, SameSite=Lax, 14-day
  max age, `https_only` in production.
- **Static files:** mounted at `/static` from `app/static`.

## Data model and invariants

- **IDs:** 32-char lowercase hex UUIDs via `uuid.uuid4().hex`.
- **Timestamps:** naive UTC in the database; the `local_dt` Jinja filter and
  `format_local_dt()` render the site timezone. Never write aware datetimes to
  a naive `DATETIME` column.
- **Sessions:** `get_session()` commits on success and rolls back on exception.
- **Schema changes:** Alembic only. Never `Base.metadata.create_all()` against a
  real database.
- **46 tables** at head. Notable conventions: `friendships` and `conversations`
  use canonical ordered pairs (`user_a < user_b`); `message_events` is both the
  SSE outbox and the event-ID namespace; `site_settings` is a key/value table.

### Points

- `points_ledger` is append-only: no UPDATE/DELETE, corrections are new rows.
- Every transaction carries a unique `idempotency_key`; retries are no-ops.
- `users.points_balance` is the active balance, `points_reserved` holds pending
  invite costs. There is no lifetime column (dropped in `c9d0e1f2a3b4`).
- The leaderboard and levels use the current `points_balance`, so spending
  changes rank.
- Operations live in `app/services/points.py`: `credit`, `charge`, `reserve`,
  `release`.

### Vault

- 2–10 links per title; the `/contribute/` form rejects fewer.
- Links are moderated unless the user has `can_auto_approve=True`.
- An approved link pays points once, keyed `vaultlink:reward:{id}`.
- **IMDb links are identity metadata, not downloads:** the title page lists
  only `kind != imdb` links behind click-to-reveal. With no real links it shows
  "No links to show yet" instead of an empty reveal button, and signed-in
  users always see the suggestion form (shared component
  `app/templates/components/vault.html`).
- **Admin edit pages edit links in place:** the movie/series forms send one
  label, URL, and hidden id per row plus tick-to-remove ids;
  `vault.replace_admin_links()` deletes ticked rows, updates the rest, and
  appends new rows (blank URL = remove that row).

### Titles and images

- Creating or importing a title assigns its default category automatically —
  `Movies` for a Movie, `Series` for a Series (created on first use) — in the
  admin forms, IMDb import (`save_title` / `enrich_title`), and `/contribute/`.
- Blank poster/backdrop URL in an admin edit form **clears the field** (helper
  text on the form says so); pasting a URL previews the image instantly via
  inline script in `movie_form.html` / `series_form.html`.

### Images

There are **no file uploads**. Posters, backdrops, and avatars are external
HTTPS URLs; `app/services/media.py::image_url` validates catalog fields through
`avatar_service.validate_avatar_url`, which rejects non-HTTPS schemes,
credentials, localhost, and private/reserved IPs. Pillow is not a dependency.

## Settings

Configuration is `MOVIEHUB_*` environment variables through pydantic-settings
(`app/core/config.py`). Values saved in the admin panel are stored in the
`site_settings` table and override `.env`:

- `site_settings.apply_stored()` runs at startup.
- `site_settings.apply_live()` runs after a panel save; the mapping in `_LIVE`
  covers site name, base URL, minimum password length, points values,
  invitation expiry, mail enablement, and SMTP fields.
- Rate limits are panel-editable: per-scope budgets (`rate_limit:<scope>`) and
  the general default (`rate_limit_default`) are stored in `site_settings`,
  applied through `apply_live()`, and hydrated at startup via `apply_stored()`.
  The decorator value is the default; see `app/core/ratelimit.py`
  (`set_policies`, `set_default_limit`, `reset_policies`) and the
  "Rate limiting" card on the settings page.
- Registration mode and the verification requirement are stored in the table
  and read where needed (the register page and the application-approval flow).
- A blank SMTP password in the panel keeps the existing secret.
- The site timezone uses IANA names (`Asia/Dhaka`) via `zoneinfo`, not pytz.

## Email

Transactional email is never sent inside a request. Routes call
`enqueue_email()` to write an `email_outbox` row in their own transaction; the
worker (`app/services/email_worker.py`) drains it in batches of 10.

- PostgreSQL claims rows with `FOR UPDATE SKIP LOCKED`; SQLite flips status.
- Retries back off 1, 2, then 4 minutes; `max_attempts` defaults to
  `MOVIEHUB_EMAIL_MAX_RETRIES` (3).
- Recipient refusals (`SMTPRecipientsRefused`) fail permanently without retrying.
- Jobs stuck in `processing` for 10+ minutes are re-queued.
- Templates are HTML + optional TXT pairs under `app/templates/emails/`.

## Real-time social features

One authenticated SSE stream per browser tab at `GET /api/events/stream`, plus
JSON `POST /api/messages/*` mutations (CSRF in the body). `message_events` is a
transactional outbox; reconnect replays via `Last-Event-ID`. The dispatcher is
in-process, so **run a single app process** unless you add a Redis-backed
`EventDispatcher`. Presence is live-connection or `last_seen_at` within 90
seconds. Details in `docs/ARCHITECTURE.md`.

## Security rules

- **CSRF:** every POST calls `check_csrf(request, csrf_token)`.
- **Roles:** admin routes use `require_roles(...)`; unauthorized callers get 403.
- **Passwords:** minimum is configurable (default 12), maximum 128, enforced by
  `password_problem()`.
- **Login lockout:** 5 failures per email → 15-minute in-memory lockout.
- **Turnstile:** optional Cloudflare bot check on login, register,
  forgot-password, and resend-verification; verified server-side and fails
  closed. Disabled only when `MOVIEHUB_TURNSTILE_SECRET_KEY` is blank.
- **Rate limiting:** slowapi, one `Limiter` in `app/core/ratelimit.py`.
  Policies are `@limit(...)` decorators on routes; never build a per-router
  limiter. Key on the session user id for authenticated actions, client IP for
  anonymous. `X-Forwarded-For` / `X-Real-IP` are trusted only when the socket
  peer is listed in `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`. 429s render
  `errors/429.html` for browsers and JSON for `/api/`, with `Retry-After` and a
  concrete wait ("Try again in 53 seconds."). `/api/events/stream`, `/healthz`,
  and static files are exempt. Limits and defaults are editable in the admin
  panel (persisted in `site_settings`); each decorator's value is only the
  default. Tests run with the limiter off; `tests/test_rate_limit.py` turns it
  on and resets storage and policies.
- **Secrets:** never commit `.env`. The app refuses to start with the dev secret
  outside the `test` environment.
- **Templates:** Jinja autoescape stays on; never mark user input safe.
- **CSP:** the app sends a strict default with `unsafe-inline` and the Tailwind,
  HTMX, and Cloudflare Turnstile origins that the templates require.

## Testing

Integration-first: tests hit real routes with `TestClient` against a temporary
SQLite database. Only external services (the IMDb scraper) are stubbed.

```bash
uv run pytest -q                      # 301 tests
uv run pytest tests/test_social_*.py -q
uv run pytest tests/test_sse_events.py -q
uv run pytest tests/test_rate_limit.py -q
```

- `tests/conftest.py` sets `MOVIEHUB_ENVIRONMENT=test`, `MOVIEHUB_RATE_LIMIT_ENABLED=false`,
  points the DB at a temp SQLite file, creates the schema with `create_all`, and
  wipes tables between tests. **A new model must be added to the isolation
  delete list.**
- Largest suites: `test_vault.py` (52), `test_sse_events.py` (26),
  `test_rate_limit.py` (24), `test_auth.py` (19), `test_points.py` (16).
- `_probe_social_routes.py` is a manual probe, not a collected test.
- No coverage gate is configured; `pytest-cov` is not a project dependency.
- Every bug fix should land with a regression test.

## Conventions

- Line length ~120 chars; imports grouped stdlib / third-party / app (no linter config is committed).
- Type hints on new code (Pydantic v2, `Mapped[...]` on models).
- `snake_case` functions, `PascalCase` models and enums.
- Comments explain *why*, not *what*.
- Do not add dependencies for what the standard library or an existing package
  already does.

## Common tasks

**Add an admin page**

1. Create `app/routers/admin/<feature>.py` with
   `APIRouter(include_in_schema=False, prefix="/admin-panel/<feature>")`.
2. Gate routes with `require_roles(Role.SUPER_ADMIN)` or `Role.ADMIN`.
3. Register it in `app/main.py`.
4. Link it from `app/templates/admin/partials/sidebar.html`.
5. Add tests under `tests/`.

**Add a panel setting**

1. Add a key constant in `app/services/site_settings.py`.
2. Add it to `_LIVE`, `_BOOL_KEYS`, or `_INT_KEYS` if it is applied live.
3. Add the form field in `app/templates/admin/settings.html`.
4. Render and save it in `app/routers/admin/settings.py` (clamp numeric input).
5. Extend `tests/test_auth.py::test_settings_save_applies_values_live`.

**Add an email template**

Create `app/templates/emails/<name>.html` and `<name>.txt`, then enqueue with
`template_name="<name>"`. Rendering reads `base_url`, `site_name`, and `now` from
context automatically.

## Environment variables

- **Required for production:** `MOVIEHUB_SECRET_KEY`, `MOVIEHUB_DATABASE_URL`.
- **Common:** `MOVIEHUB_ENVIRONMENT`, `MOVIEHUB_SITE_NAME`,
  `MOVIEHUB_APP_BASE_URL`, `MOVIEHUB_TIMEZONE`, `MOVIEHUB_REGISTRATION_MODE`,
  `MOVIEHUB_REQUIRE_EMAIL_VERIFICATION`, SMTP values, token lifetimes, email
  retry/interval, `MOVIEHUB_RESEND_VERIFICATION_COOLDOWN_SECONDS`, Turnstile
  keys, `MOVIEHUB_RATE_LIMIT_*`.
- **Panel-editable:** site name, base URL, registration mode, verification,
  minimum password length, all points values, invitation expiry, all rate
  limits (per-route budgets + general default), and SMTP
  settings.
- **Env-only:** environment, secret key, database URL, timezone, password max
  length, SMTP TLS/timeout, token lifetimes, email retry/interval, Turnstile
  values, and the rate-limit infra values (`MOVIEHUB_RATE_LIMIT_ENABLED`,
  `STORAGE_URI`, `TRUSTED_PROXIES`, `STRATEGY`, plus first-boot `DEFAULT`).

`.env.example` documents every current setting.

## Known limitations

| Limitation | Impact | Path forward |
|---|---|---|
| SSE dispatcher is in-process | Live events split across `--workers > 1` | Redis Pub/Sub `EventDispatcher` |
| Email worker is per-process | Extra polling with multiple workers; duplicates are prevented on PostgreSQL by `SKIP LOCKED` | Run one app process |
| In-memory login lockout | Resets on restart, per process | Shared store if that matters |
| Rate-limit counters in-process (`memory://`) | Resets on restart; each worker keeps its own buckets, so limits multiply with `--workers > 1` | Set `MOVIEHUB_RATE_LIMIT_STORAGE_URI=redis://…` before scaling out (no code change) |
| IMDb scraper depends on curl-cffi | Cloudflare changes can break imports | Fall back to manual fields or TMDB |
| Tailwind/HTMX from CDN | Runtime third-party dependency; CSP needs `unsafe-inline` | Compile Tailwind, vendor HTMX with SRI |
| SMTP password stored plaintext in `site_settings` | DB readers can see it | Keep it in `.env`, leave the panel field blank |
| Session auth only | No token API for native clients | Add JWT if a mobile app is built |
| No page cache | DB-bound latency under load | Add Redis when metrics justify it |

## Documentation

| File | Purpose |
|---|---|
| `README.md` | User-facing overview and quick start |
| `CLAUDE.md` | Claude-specific agent guide (mirrors this file) |
| `docs/PRD.md` | Product requirements and user flows |
| `docs/ARCHITECTURE.md` | Stack, layout, settings, auth, security, social/SSE protocol |
| `docs/DATABASE_SCHEMA.md` | Tables, columns, indexes, migration history |
| `docs/DESIGN_SYSTEM.md` | Colors, typography, components, accessibility |
| `docs/IMPLEMENTATION_PLAN.md` | Build phases, migration order, decision log |
| `docs/TESTING.md` | Test strategy, inventory, fixtures, debugging |
| `docs/DEPLOYMENT.md` | Production setup, Docker, nginx, systemd, backups |
| `docs/PROJECT_COMPLETE.md` | Build status and statistics |

If a change alters counts, paths, commands, schema, or behavior described in
any of these files, update them in the same change.

## Repository map

This repository is indexed by Graphify (`graphify-out/`). Prefer the graph for
symbol definitions, callers, dependencies, and blast radius before falling back
to grep; refresh it with `/graphify --update` when it looks stale.
