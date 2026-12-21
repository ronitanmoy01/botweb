# MovieHub

A movie and TV series discovery platform with community-contributed watch links, moderation, and a points-based reputation system.

FastAPI · SQLAlchemy 2 (async) · Jinja2 · HTMX · Tailwind · PostgreSQL · slowapi | **301 tests passing**

---

## What it does

**Catalog** — Movies and series with IMDb metadata import, seasons/episodes, taxonomies (genres, categories, languages, countries), external poster/backdrop image URLs, draft → published → archived workflow, and slug redirects when titles are renamed. Creating, importing, or contributing a title auto-assigns the default `Movies` or `Series` category (created on first use).

**Secure vault** — Each title carries 2–10 watch links behind a click-to-reveal panel, attributed to the member who added them. IMDb links are metadata, not downloads: they are filtered out of the list, and with no real links the panel shows "No links to show yet" plus a suggest-link form for signed-in users (anonymous visitors see the panel only once there are ≥2 links). Submissions run through a moderation queue; trusted members can be granted auto-approve. Approved links pay out points, and admins can edit links in place from the movie/series edit form (blank URL removes).

**Community & Social** — Invite-based or public registration with an admin approval queue, optional email verification, favorites, watchlist, reviews, comments, public profiles, leaderboard, friends system (send/accept/reject requests, block/unblock), real-time one-to-one messaging (SSE + HTTP REST, typing indicators and read receipts), member directory with online status, and notifications (friend requests, messages).

**Points** — An immutable, idempotent ledger (credit / charge / reserve / release). Members earn on approved contributions and verified invitees, and spend on invites and display-name changes.

**Admin panel** — One settings page controls site name, base URL, registration mode, verification, password length, every points value, and SMTP. Changes persist in the database and apply without a restart.

**Abuse protection** — Per-route rate limits via `slowapi` (one central limiter in `app/core/ratelimit.py`), keyed by signed-in user or client IP. Sign-in is capped per IP *and* per account, forwarded headers are trusted only from configured proxies, and browsers get a friendly 429 page while API clients get JSON with `Retry-After`. See [Rate Limiting](docs/DEPLOYMENT.md#rate-limiting).

---

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (dependency management)
- PostgreSQL 14+ for production (SQLite works for local dev)

## Quick start

```bash
uv sync

cp .env.example .env
# Minimum to boot: MOVIEHUB_DATABASE_URL and MOVIEHUB_SECRET_KEY
# Generate a key: uv run python -c "import secrets; print(secrets.token_urlsafe(48))"

uv run alembic -c app/alembic.ini upgrade head
uv run python -m app.scripts.create_admin   # interactive
uv run uvicorn app.main:app --reload
```

Open <http://localhost:8000> and sign in with the admin account you just created.

---

## Configuration

Everything is `MOVIEHUB_*` and documented inline in `.env.example`. Two things to know:

1. **`.env` seeds the first boot.** Values saved from `/admin-panel/settings/` live in the `site_settings` table and win over `.env` from then on. Change those in the panel, not the file.
2. **Some values still need a restart.** `SECRET_KEY`, `DATABASE_URL`, `TIMEZONE`, `ENVIRONMENT`, token lifetimes, the email worker's retry/interval, `MOVIEHUB_RATE_LIMIT_ENABLED`, `MOVIEHUB_RATE_LIMIT_STORAGE_URI`, `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`, and `MOVIEHUB_RATE_LIMIT_STRATEGY` are env-only — the panel does not manage them.

The settings panel covers: site name, base URL, registration mode, email verification, minimum password length, all points values, all rate limits (per-route budgets and the general default, editable live without a restart), and SMTP (host, port, username, password, SSL toggle, from-address, from-name, support email) with a test-send button.

Rate limiting is configured in the **admin settings panel** (`/admin-panel/settings/` → Rate limiting): every endpoint's budget and the general default, editable live. The env-only knobs are the master switch `MOVIEHUB_RATE_LIMIT_ENABLED`, the first-boot default `MOVIEHUB_RATE_LIMIT_DEFAULT`, the storage backend `MOVIEHUB_RATE_LIMIT_STORAGE_URI`, `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`, and `MOVIEHUB_RATE_LIMIT_STRATEGY` (defaults in `.env.example`; full explanation in [DEPLOYMENT.md](docs/DEPLOYMENT.md#rate-limiting)). Limits saved in the panel are stored in `site_settings` and survive restarts.

Production notes:

- The app **refuses to start** with the development secret key when `MOVIEHUB_ENVIRONMENT=production`.
- Session cookies are `https_only` in production, so TLS must terminate in front of the app.
- Set `MOVIEHUB_APP_BASE_URL` to the real public URL — email links are built from it, never from the request `Host` header.
- Behind a load balancer, list its address in `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES` or every client shares one per-IP bucket; for more than one app process, point `MOVIEHUB_RATE_LIMIT_STORAGE_URI` at Redis.

---

## How to run one thing well

**Migrations**

```bash
uv run alembic -c app/alembic.ini revision --autogenerate -m "add column"
uv run alembic -c app/alembic.ini upgrade head
# or: uv run moviehub --migrate
```

Never `Base.metadata.create_all()` against a real database.

**Tests**

```bash
uv run pytest -q            # 301 tests, ~108s
uv run pytest tests/test_vault.py -q
uv run pytest tests/test_social_*.py -q   # social suite
uv run pytest tests/test_rate_limit.py -q # rate limits (turns the limiter on)
```

Integration-first: real routes, real (temporary SQLite) database, external services stubbed. Every bug fix lands with a test that would have caught it.

**IMDb import**

```bash
uv run python -m app.scripts.import_imdb "https://www.imdb.com/title/tt1234567/"
# or: /admin-panel/movies/ → Import from IMDb
```

**Points adjustment**

```bash
uv run python -m app.scripts.add_points user@example.com 500 "contest winner"
```

---

## Project layout

```
app/                # importable package; owns templates, static, migrations, alembic.ini
  core/             config, async database, templating, security (Argon2, CSRF), rate limiting (slowapi)
  models/           46 tables in total — users, catalog, community, vault, email, tokens, audit, settings, social
  services/         points, invitations, vault, email + worker, site_settings, media, social, presence
  routers/          public · auth · member · community · admin
  dependencies/     current user, role gates, CSRF
  scripts/          create_admin, import_imdb, add_points, seed_taxonomies
  templates/        79 HTML + 6 TXT Jinja2 templates
  static/           css/app.css, js/chat.js, images
  migrations/       21 Alembic revisions — head e2d4c8f7a1b3e5d9
tests/              301 tests, 25 files
docs/               PRD, ARCHITECTURE, DATABASE_SCHEMA, DESIGN_SYSTEM,
                    IMPLEMENTATION_PLAN, TESTING, DEPLOYMENT, PROJECT_COMPLETE
```

---

## Design decisions worth knowing

**Async end to end.** No sync DB calls in request handlers. The IMDb scraper (`curl-cffi`, sync-only) runs through `asyncio.to_thread()`.

**Server-rendered, no build step.** Jinja2 + HTMX + Tailwind CDN. There is no `npm install`. For production you can compile Tailwind standalone and vendor HTMX with an SRI hash — the app does not require it.

**Ledger, not a balance column.** Every points change is an append-only row with a unique `idempotency_key`. Retries cannot double-credit. Balance columns are caches maintained by the same service.

**Settings in the database, applied live.** `site_settings` hydrates the `Settings` singleton at startup and is re-applied on save, so an admin's change takes effect immediately and survives the next restart.

**Sessions, not JWTs.** Server-rendered pages need no refresh-token machinery. 14-day expiry, HttpOnly, SameSite=Lax, plus a per-email login lockout after 5 failures.

---

## Known limitations

| Limitation | Why it matters | Fix |
|---|---|---|
| Email worker + real-time chat run in-process | `--workers > 1` can send duplicate emails and splits SSE streams across processes | Run one app process, or add Redis Pub/Sub for the event dispatcher + `SKIP LOCKED` for email |
| Rate-limit counters live in process memory | `memory://` resets on restart and each worker keeps its own buckets, so effective limits multiply with `--workers > 1` | Point `MOVIEHUB_RATE_LIMIT_STORAGE_URI` at Redis before scaling out — no code change |
| SMTP password stored plaintext in `site_settings` | Anyone with DB read access can see it | Leave the panel field blank and keep it in `.env` |
| CSP allows `unsafe-inline` | Templates use inline handlers | Move JS to external files |
| IMDb scraper depends on curl-cffi | Cloudflare changes can break import | Falls back to manual entry; TMDB API is the alternative |
| No page cache | DB-bound latency under load | Add Redis when metrics justify it |

---

## Deployment

Full guide in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md): PostgreSQL setup, nginx, systemd, Docker, health check (`/healthz`), backups, upgrade procedure, and the security checklist.

```bash
git pull && uv sync && uv run alembic -c app/alembic.ini upgrade head
sudo systemctl restart moviehub
```

---

## Documentation

| Doc | Contents |
|---|---|
| [PRD](docs/PRD.md) | Requirements, user flows, success metrics |
| [Architecture](docs/ARCHITECTURE.md) | Stack, layout, auth, security headers, deployment |
| [Database schema](docs/DATABASE_SCHEMA.md) | 46 tables, indexes, FKs, migration history |
| [Design system](docs/DESIGN_SYSTEM.md) | Colors, type, components, accessibility |
| [Implementation plan](docs/IMPLEMENTATION_PLAN.md) | Build phases and decision log |
| [Testing](docs/TESTING.md) | Strategy, fixtures, coverage, debugging |
| [Deployment](docs/DEPLOYMENT.md) | Production setup end to end |
| [AGENTS.md](AGENTS.md) | Agent/contributor guide (also [CLAUDE.md](CLAUDE.md)) |

---

## Contributing

```bash
git checkout -b feature/name
uv run pytest -q          # must be green
```

Commit messages follow Conventional Commits. `.env` is gitignored and must never be committed. No linter or formatter is configured in the project dependencies; match the surrounding style.

---

## License

Specify before public distribution — add a `LICENSE` file and update this section.
