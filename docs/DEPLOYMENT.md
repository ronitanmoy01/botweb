# MovieHub — Deployment Guide

**Last updated:** December 2026  
**Migration head:** `e2d4c8f7a1b3e5d9`  
**Tests:** 301 passing

## Before anything else

`site_settings` is a database table, so a fresh deploy boots with `.env` values. Everything set in the admin **System settings** page is stored in that table and **takes precedence over `.env`** for the settings the panel manages (some are pushed onto the live config at startup, others are read from the table per request). Two consequences:

1. If you change `MOVIEHUB_SITE_NAME` in `.env` after someone saved a site name in the panel, the panel wins. Change it in the panel, or delete the row.
2. `.env` still owns what the panel cannot: `SECRET_KEY`, `DATABASE_URL`, `TIMEZONE`, `ENVIRONMENT`, and the other settings listed as env-only in `.env.example`. Those need a redeploy/restart to change.

## Production Setup

### 1. Environment Configuration

```bash
# Required
MOVIEHUB_ENVIRONMENT=production
MOVIEHUB_SECRET_KEY=<generate-strong-random-key>
MOVIEHUB_DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/moviehub

# Strongly recommended
MOVIEHUB_APP_BASE_URL=https://yourdomain.com   # used for links inside emails
MOVIEHUB_TIMEZONE=Asia/Dhaka                   # display only; DB stores UTC
MOVIEHUB_MAIL_ENABLED=false                    # turn on after SMTP is verified

# Optional overrides (also editable in the admin panel)
MOVIEHUB_SITE_NAME=MovieHub
MOVIEHUB_REGISTRATION_MODE=invite_only
MOVIEHUB_REQUIRE_EMAIL_VERIFICATION=true
MOVIEHUB_POINTS_PER_VAULT_LINK=25
MOVIEHUB_POINTS_PER_APPROVED_TITLE=50
MOVIEHUB_POINTS_PER_INVITED_MEMBER=1000
MOVIEHUB_POINTS_PER_VERIFIED_REFERRAL=0
MOVIEHUB_POINTS_PER_NAME_CHANGE=0
MOVIEHUB_INVITATION_EXPIRY_HOURS=72

# SMTP settings (also editable in admin panel; .env is fallback)
MOVIEHUB_SMTP_HOST=smtp.gmail.com
MOVIEHUB_SMTP_PORT=587
MOVIEHUB_SMTP_USERNAME=your-account@gmail.com
MOVIEHUB_SMTP_PASSWORD=your-16-character-app-password
MOVIEHUB_SMTP_USE_TLS=true                     # STARTTLS on 587
MOVIEHUB_SMTP_USE_SSL=false                    # SSL on 465
MOVIEHUB_SMTP_TIMEOUT=20
MOVIEHUB_MAIL_FROM_ADDRESS=your-account@gmail.com
MOVIEHUB_MAIL_FROM_NAME=MovieHub
MOVIEHUB_SUPPORT_EMAIL=support@yourdomain.com

# Token lifetimes (script-time only, not runtime-editable)
MOVIEHUB_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES=30
MOVIEHUB_EMAIL_VERIFICATION_TOKEN_EXPIRE_HOURS=24

# Email delivery (script-time only)
MOVIEHUB_EMAIL_MAX_RETRIES=3
MOVIEHUB_EMAIL_WORKER_INTERVAL_SECONDS=10
MOVIEHUB_RESEND_VERIFICATION_COOLDOWN_SECONDS=60

# Password policy (min is also editable in the admin panel; max is env-only)
MOVIEHUB_PASSWORD_MIN_LENGTH=12
MOVIEHUB_PASSWORD_MAX_LENGTH=128

# Cloudflare Turnstile bot protection (login/register/reset/resend forms)
MOVIEHUB_TURNSTILE_SITE_KEY=0x4AAAAAAGg-H2h7Q3hX-jNb   # public, safe to commit
MOVIEHUB_TURNSTILE_SECRET_KEY=<rotated-secret-from-dashboard>  # server-only, never commit
MOVIEHUB_TURNSTILE_HOSTNAME=yourdomain.com             # exact hostname; leave blank to derive from APP_BASE_URL
```

Generate secret key:
```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
```

**Startup refuses to boot in production with the dev secret key.** That is the one guardrail you cannot configure away.

### 2. Database Setup

```bash
# Create PostgreSQL database
createdb moviehub

# Run migrations (21 total, head e2d4c8f7a1b3e5d9)
uv run alembic -c app/alembic.ini upgrade head
# or: uv run moviehub --migrate

# Create the first super admin (interactive)
uv run python -m app.scripts.create_admin
```

Verified against PostgreSQL 16 and Neon. `asyncpg` is the driver; any `postgresql+asyncpg://` URL works.

### 3. Application Server

```bash
# Single process — simplest, and the only safe default for the email worker
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Multi-worker warning.** Two things run in-process: the email worker and the SSE dispatcher. On PostgreSQL, email claiming already uses `SELECT … FOR UPDATE SKIP LOCKED`, so a message is not picked up twice; on SQLite (dev) it is a plain status flip. The SSE dispatcher is still in-process, so live events do not cross workers. For real-time features run **one** app process (`--workers 1`); otherwise you can scale workers but users' streams split across them.

### 4. Reverse Proxy (nginx)

```nginx
server {
    listen 443 ssl http2;
    server_name yourdomain.com;

    ssl_certificate /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # SSE stream: never buffer, never cache, keep the connection open.
    location = /api/events/stream {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_cache off;
        gzip off;
        proxy_read_timeout 3600s;
    }

    location /static/ {
        alias /path/to/botweb/app/static/;
        expires 30d;
    }
}
```

The app sets `https_only` on the session cookie when `MOVIEHUB_ENVIRONMENT=production`, so TLS termination must actually happen in front of it or every login will silently fail.

### 5. Process Manager (systemd)

`/etc/systemd/system/moviehub.service`:

```ini
[Unit]
Description=MovieHub Application
After=network.target postgresql.service

[Service]
Type=simple
User=www-data
WorkingDirectory=/path/to/botweb
Environment="PATH=/path/to/botweb/.venv/bin"
EnvironmentFile=/path/to/botweb/.env
ExecStart=/path/to/botweb/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable moviehub
sudo systemctl start moviehub
```

`EnvironmentFile` keeps real credentials out of the unit file. Ensure `.env` is mode `600`.

## Docker Deployment

The repository's `Dockerfile` is the source of truth. It installs `uv`, syncs the locked runtime dependencies, copies the app, records build information, and its `CMD` runs `uv run alembic -c app/alembic.ini upgrade head` before starting uvicorn on port 8000.

The image records its commit, branch and build time into `build_info.json` and then
deletes `.git`, so the admin System Information page can show what is actually running.
Sources, in order: `GIT_COMMIT`/`GIT_BRANCH` build env (set these in CI for the exact
commit, e.g. `--build-arg GIT_COMMIT=$(git rev-parse HEAD)`), then `.git` from the
build context, then the current head of the branch from the public GitHub API (which
is what a platform building from a file snapshot gets).

`docker-compose.yml`:

```yaml
services:
  web:
    build: .
    ports:
      - "8000:8000"
    env_file:
      - .env
    environment:
      - MOVIEHUB_ENVIRONMENT=production
      - MOVIEHUB_DATABASE_URL=postgresql+asyncpg://user:pass@db:5432/moviehub
    depends_on:
      - db

  db:
    image: postgres:16
    environment:
      - POSTGRES_DB=moviehub
      - POSTGRES_USER=user
      - POSTGRES_PASSWORD=pass
    volumes:
      - pgdata:/var/lib/postgresql/data

volumes:
  pgdata:
```

The container's `CMD` applies migrations on start. To do it explicitly (e.g. before first start, or from a job): `docker compose run --rm web uv run alembic -c app/alembic.ini upgrade head`.

## Email (SMTP)

Configure in the admin panel (`/admin-panel/settings/` → Email), not in `.env`, once you are past first boot:

1. Set host, port, username, **app password**, from-address, from-name.
2. Enable **Email sending**.
3. Use **Send test email** on the same page.
4. Check `/admin-panel/email/log/` for delivery status and any SMTP error.

Gmail requires a 16-character app password — never the account password. Port 587 uses STARTTLS (leave "Use SSL" unchecked); port 465 uses SSL.

**The SMTP password is stored in plaintext in `site_settings`.** That table is admin-only, but anyone with database read access can see it. If that matters for your deployment, keep the password in `.env` instead by never typing one into the panel (an empty panel field means "use `.env`").

If mail is misconfigured the site still works: the worker logs a warning and does not start. Verification and reset links then only exist in the mail log, so admins can retrieve them manually.

## Rate Limiting

Routes are rate-limited with `slowapi` (one central `Limiter` in `app/core/ratelimit.py`; endpoint policies sit on the route decorators). Every route inherits the general default unless it has its own policy or is exempt (SSE, `/healthz`, static files).

**Environment variables** (all `MOVIEHUB_` prefixed):

| Variable | Default | Notes |
|---|---|---|
| `MOVIEHUB_RATE_LIMIT_ENABLED` | `true` | Master switch; `false` disables every limit (tests set this). |
| `MOVIEHUB_RATE_LIMIT_DEFAULT` | `120/minute` | Fallback for routes without their own limit. Blank disables the fallback. |
| `MOVIEHUB_RATE_LIMIT_STORAGE_URI` | `memory://` | `memory://` is process-local and resets on restart. Use `redis://host:6379/0` (or any `limits` backend) when running multiple workers/instances. |
| `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES` | *(blank)* | Comma-separated proxy IPs whose `X-Forwarded-For` / `X-Real-IP` headers are trusted. Blank means only the socket peer is used — behind an unlisted proxy every client shares the proxy's bucket (still safe, just coarse). |
| `MOVIEHUB_RATE_LIMIT_STRATEGY` | `fixed-window` | `fixed-window` or `moving-window`. |

**Enforcement rules:**

- **Identity:** authenticated actions key on the session user id; anonymous traffic keys on the client IP. Sensitive policies stack two limits — sign-in is `5/minute;20/hour` per IP *and* per submitted account; search is `60/minute` per IP *and* per signed-in user. The user/account half is exempt (`exempt_when=anonymous` / `no_account`) when the request has no identity to key on, so anonymous traffic is counted once per IP, not twice.
- **Proxies:** forwarded headers are read only when the socket peer is in `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`, so a client cannot spoof a new identity to dodge a per-IP limit. Set that variable to your Northflank/nginx load-balancer address(es) so limits track the real client. `X-Forwarded-For` uses its left-most entry; `X-Real-IP` is the fallback.
- **429 responses:** browsers get the rendered `errors/429.html` page, API/JSON clients get `{"error": "<message>"}`; both carry `Retry-After` (seconds) and `X-RateLimit-*` headers. The message ends with the actual wait — "Too many sign-in attempts. Try again in 53 seconds." — computed from the failing bucket's reset time, so a visitor knows whether to retry now or come back later. Nothing internal is exposed.
- **SSE and probes:** `/api/events/stream` is exempt so long-lived streams and heartbeats are never counted, and `/healthz` is exempt so the load balancer's uptime probe cannot be throttled. Static files are not limited.
- **Tests:** the suite sets `MOVIEHUB_RATE_LIMIT_ENABLED=false`; `tests/test_rate_limit.py` turns it on per test and resets storage.

**Default endpoint limits:** sign-in `5/min;20/hr` (IP + account), registration `3/hr` (IP), password-reset request `3/hr` (IP + account), password-reset submit `5/hr` (IP + account), email verification `5/hr` (IP + user), resend verification `3/hr` (user), logout `5/min`, profile name `10/hr`, avatar `5/hr`, privacy settings `20/hr`, invite create `10/hr`, invite revoke `20/hr`, contribution submit `10/hr`, suggest link `20/hr`, send message `30/min;300/hr`, message search `30/min`, reactions `60/min`, edit/delete/mute message `20-30/min`, message read/typing/presence/sync `120/min`, friend send/remove/block/unblock/reject/cancel `30/hr`, friend accept `20/hr`, favorite/watchlist toggle `30/min`, comments `15/min;100/hr`, comment edit/delete `20/min`, reviews `10/hr`, rating delete `20/min`, reports `10/hr`, notifications `60-120/min`, search `60/min` (IP + user), title detail `120/min` (IP), public profile `120/min` (IP), general default `120/min` (IP or user — covers admin-panel mutations and undecorated GETs).

**Customizing a limit:** every endpoint budget and the general default are editable at **Admin panel → System settings → Rate limiting** (`/admin-panel/settings/`), grouped by area. Values use slowapi syntax (`5/minute`, `30/minute;300/hour`, `10/hour`); an unparseable value is rejected with a flash message and the stored value kept. Saved values persist in `site_settings` (`rate_limit:<scope>`, `rate_limit_default`) and apply on the next request — no restart, no redeploy. Changing the decorator in source is only needed to change the *default* a fresh database starts from; e.g. `@limit("5/minute;20/hour", key_func=per_ip, scope="login")` in `app/routers/auth/accounts.py`. Routes without `scope` get independent per-endpoint buckets; routes sharing a `scope` share one budget (the HTML and JSON send-message routes both use `message_send`). Leave a route undecorated to inherit `RATE_LIMIT_DEFAULT`.

**Policy rows with no matching route:** the app has no separate "accept invitation" route (accepting an invitation *is* the registration form, covered by `3/hr` per IP, which is stricter than 20/hr), no standalone "change password" route (password changes go through reset-password, `5/hr` per IP and account), and no contact form. If one of those is added later, decorate it with the matching limit.

**Memory storage caveat:** with `memory://` the counters live in one process's RAM. A restart clears every bucket, and `--workers > 1` or multiple instances each keep their own, so effective limits multiply per worker. Point `MOVIEHUB_RATE_LIMIT_STORAGE_URI` at Redis before scaling out; no code changes are needed.

## Health Check

`GET /healthz` runs `SELECT 1` and returns 503 if the database is unreachable. Point the load balancer / uptime monitor at it.

## Security Checklist

- [ ] `MOVIEHUB_SECRET_KEY` set to a strong random value (startup enforces this in production)
- [ ] HTTPS enabled (session cookie is `https_only` in production)
- [ ] `MOVIEHUB_APP_BASE_URL` matches the real public URL (broken email links otherwise)
- [ ] Database password secured, not in the unit file
- [ ] `.env` mode `600`, code `644`
- [ ] Admin panel accessible only to trusted staff — every settings change is audited
- [ ] `MOVIEHUB_REGISTRATION_MODE` set as intended (invite-only is the safer default)
- [ ] `MOVIEHUB_REQUIRE_EMAIL_VERIFICATION=true` if you rely on the referral-reward deferral
- [ ] Backups configured
- [ ] Error monitoring configured
- [ ] `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES` lists your load balancer, or per-IP limits are coarse (see Rate Limiting)
- [ ] Dependencies updated (`uv lock --upgrade` on a schedule, test before deploy)

## Backup

```bash
# Database — site_settings, points ledger, users, contributions all live here
pg_dump moviehub > backup_$(date +%Y%m%d).sql
```

The database is the source of truth. `.env` should be backed up separately in a secret store — losing it does not lose data, but you will need to regenerate the secret key (which logs everyone out).

## Upgrading

```bash
git pull
uv sync
uv run alembic -c app/alembic.ini upgrade head
sudo systemctl restart moviehub
```

Restarting re-reads `site_settings` at startup, so admin-panel values are re-applied to the new process automatically.

## Monitoring

- Logs: `journalctl -u moviehub -f`
- Mail queue depth and failures: `/admin-panel/email/log/`
- Admin activity: `/admin-panel/audit/`
- View counts: `/admin-panel/analytics/`
- DB: connection pool tuning via `asyncpg` connect args if you see exhaustion under load

## Known Production Gaps

| Gap | Impact | Workaround |
|---|---|---|
| SSE dispatcher is in-process | Live events split across `--workers > 1` | Run one app process, or add a Redis Pub/Sub `EventDispatcher` |
| Email worker runs per process | Extra polling; duplicates are prevented by `SKIP LOCKED` on PostgreSQL | Run one app process |
| SMTP password plaintext in DB | DB reader can see it | Leave panel password blank, use `.env` |
| Tailwind/HTMX from CDN | Third-party dependency at runtime, CSP needs `unsafe-inline` | Compile Tailwind standalone CLI, vendor HTMX with SRI |
| IMDb scraper uses curl-cffi | Cloudflare changes can break imports | Falls back to manual fields; or add a TMDB API key |
| No page cache | DB-bound latency under load | Add Redis when metrics justify it |
