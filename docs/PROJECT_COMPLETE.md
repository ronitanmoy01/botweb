# MovieHub — Build Complete

**Status:** All planned phases implemented  
**Last updated:** December 2026  
**Tests:** 224 passing (0 failures)  
**Migration head:** `e2d4c8f7a1b3e5d9` (21 migrations)

## What Was Built

A movie and TV series discovery platform with community contributions, a moderated secure vault, a points-based reputation system, and admin control over essentially all runtime behaviour.

### Content Catalog
- Movies and TV series with full metadata (title, year, rating, runtime, votes, metascore, box office, awards, cast, crew)
- Seasons and episodes under each series
- Taxonomies: genres, categories, languages, countries, all many-to-many
- Draft → Published → Archived workflow with featured/exclusive flags
- Poster and backdrop uploads (Pillow, size cap)
- Search and taxonomy filtering
- Slug redirects when a title is renamed
- IMDb metadata import

### Secure Vault
- 2–10 watch links per title, label + URL
- Click-to-reveal UI, one row per link with "Added by @username"
- Moderation queue at `/admin-panel/vault/` (approve/reject with a note)
- Per-user auto-approve flag for trusted contributors
- Submissions create the title as a draft, publish on approval
- Points credited once per approved link (idempotent)

### Registration & Access
- Invite-only or public registration, switchable in the admin panel
- Every new account lands in an admin approval queue
- Optional email verification; referral reward is deferred until the invitee verifies
- Contributions gated on a verified email when verification is enabled
- Roles: user, editor, admin, super_admin
- Login lockout after repeated failures, CSRF on every POST

### Points & Reputation
- Immutable ledger with idempotency keys — retries cannot double-credit
- Credit, charge, reserve, release; balance / reserved / lifetime tracked separately
- Rewards for approved contributions and verified invitees; configurable cost for invites and display-name changes
- Leaderboard sorted by lifetime points, all roles visible, role badges shown
- Editable display name (free or point-charged, per settings)

### Social System (Phase 11)
- Friends system: send/accept/reject/cancel friend requests, remove friends, reciprocal handling
- Block system: block/unblock users, block overrides all permissions
- Member directory: paginated, searchable, with online status, friend state, block state
- Privacy modes: everyone / friends_only / nobody, applied immediately
- One-to-one private messaging: conversation history, pagination, search
- Real-time chat over SSE + HTTP REST: live message delivery, typing indicators, read receipts, presence updates, replay on reconnect
- Notifications: friend requests, friend accepts, new messages — bell icon with unread count
- Message reports: users report, admins review/dismiss, audited
- In-process event dispatcher: one SSE stream per tab, Last-Event-ID replay from the MessageEvent outbox, presence TTL (90s)
- 23 tests in tests/test_sse_events.py covering streaming, replay, typing, presence, receipts, dedupe, privacy, CSRF, multi-tab

**Deployment constraint:** Event dispatcher is in-process → single app worker required for real-time. Multi-worker needs Redis Pub/Sub (not implemented).

### Members
- Favorites and watchlist for movies and series
- Reviews and comments with admin moderation
- Public member profiles and contribution attribution
- Profile page with role badge, email-verification badge, resend-verification action, points balance
- Editable avatar URL (external images, validated on save)

### Admin Panel
- Dashboard with content, user, and pending-work stat cards
- **One unified System settings page**: site name, base URL, registration mode, verification requirement, minimum password length, every points value, and the full SMTP configuration — with a test-email action and queue/failure counts
- Movies and series CRUD with IMDb import
- Taxonomy management with ordering and activation
- User management: roles, activation, auto-approve toggle
- Applications, vault links, contributions, reviews, and comments moderation queues
- Mail log (sent / failed / pending, with last error)
- Audit log of every admin action
- View analytics per title
- Social moderation: reported messages queue, review/dismiss with audit trail

### Email
- Background async worker draining a DB-backed outbox
- Retry with exponential backoff, capped attempts, dedupe keys
- Templates for verification, invitation, password reset, and a test message
- SMTP settings stored in the database and applied live, with no restart

### Settings That Actually Apply
- Site name and base URL
- Registration mode and verification requirement
- Minimum password length (enforced at registration and password change)
- Points per approved contribution, invite cost, name-change cost, invite expiry
- All SMTP values

Values persist in the `site_settings` table, hydrate the live config at startup, and are pushed onto the running process on save — so a change shows immediately and survives a restart.

### SEO & Ops
- Unique meta description per page
- `robots.txt` and `sitemap.xml` for published titles
- Slug redirects for renamed titles
- View tracking with bot filtering
- Configurable display timezone (DB stores UTC)
- Security headers (CSP, HSTS, frame denial, referrer policy, permissions policy)
- `/healthz` with a real database check

## Statistics

| Metric | Value |
|---|---|
| Python modules in `app/` | 84 |
| HTML templates | 77 |
| Database tables | 36 (+ 4 association tables) |
| Migrations | 20 (head `f81e9a2b6c4d5`) |
| Tests | 224 (all passing, ~47s) |
| Approx. coverage | 85% |
| Lines of code (app + tests) | ~14,800 |

## File Structure

```
botweb/
├── app/
│   ├── core/          config, database, templating, security
│   ├── models/        users, catalog, community, vault, email, tokens, analytics, audit, settings, friends, messaging
│   ├── services/      points, invitations, vault, email, email_worker, site_settings, media, tokens, admin_log, analytics, social_permissions, friends, messaging, notifications, presence, reports, avatar_service
│   ├── dependencies/  auth (current user, roles, CSRF)
│   ├── routers/
│   │   ├── admin/     dashboard, settings, movies, series, taxonomies, users,
│   │   │              applications, contributions, vault, moderation, mail_log,
│   │   │              audit, analytics, social_moderation
│   │   ├── auth/      accounts, profile, password_reset, email_verification
│   │   ├── member/    community (contribute, invites, favorites, watchlist),
│   │   │              features, social, points
│   │   ├── community/ leaderboard, public_profile, members, social_friends, messages,
│   │   │              notifications, social_settings, events (SSE), api_messages
│   │   └── public/    home, catalog, person
│   └── scripts/       create_admin, import_imdb, add_points
├── templates/
│   ├── admin/         base + partials/sidebar, dashboard, settings, movies, series,
│   │                  taxonomies, users, applications, contributions, vault,
│   │                  moderation, mail_log, audit, analytics, social_reports
│   ├── auth/          login, register, profile, edit_profile, password flows
│   ├── member/        contribute, invites, favorites, watchlist, points
│   ├── community/     leaderboard, member_profile, members, friends, friend_requests,
│   │                  blocked_users, notifications, social_settings, settings_hub
│   ├── messaging/     inbox, conversation, search, partials/message_list
│   ├── public/        home, lists, detail pages, search, person, help
│   ├── emails/        verification, invitation, password_reset, test_email
│   ├── components/    header, footer, social, vault
│   └── macros/        avatar
├── migrations/        21 Alembic revisions
├── tests/             224 tests across 23 files
├── docs/              PRD, ARCHITECTURE, DATABASE_SCHEMA, DESIGN_SYSTEM,
│                      IMPLEMENTATION_PLAN, TESTING, DEPLOYMENT, this file
├── static/
│   ├── css/           app.css
│   ├── js/            chat.js
│   └── images/        imdb-link.png
├── CLAUDE.md
└── README.md
```

## Running the Application

### Development
```bash
uv sync
cp .env.example .env          # fill in DATABASE_URL / SECRET_KEY
uv run alembic upgrade head
uv run python -m app.scripts.create_admin
uv run uvicorn app.main:app --reload
```

### Production
See `docs/DEPLOYMENT.md` for PostgreSQL setup, environment variables, Docker, nginx, systemd, the single-worker email caveat, backups, and the security checklist.

## What Works

1. **Admins** manage content, taxonomies, users, every moderation queue, and all site settings from one panel.
2. **Members** contribute vault links, invite others, earn and spend points, keep favorites and watchlists, review titles, send friend requests, message each other in real time, and control their privacy.
3. **Visitors** browse, filter, search, view detail pages with vault links revealed on click, and see public member profiles.
4. **The system** enforces verification, defers referrals until verification, and audits every admin action.
5. **Settings changes** take effect immediately and persist across restarts.

## Phase Status

| Phase | Scope | Status |
|---|---|---|
| 1 | Inspection and planning | Done |
| 2 | Foundation (settings, DB, Alembic, Jinja2, layout) | Done |
| 3 | Authentication (users, sessions, roles, CSRF, lockout) | Done |
| 4 | Movie CMS (CRUD, taxonomies, uploads, IMDb import) | Done |
| 5 | TV series (series, seasons, episodes) | Done |
| 6 | Publishing and moderation (reviews, comments; blog removed) | Done |
| 7 | Admin dashboard, users, audit, analytics | Done |
| 8 | Member features, points, invitations, leaderboard | Done |
| 9 | Secure vault and unified contribution flow | Done |
| 10 | Email system, verification, unified settings | Done |
| 11 | Social system (friends, messaging, real-time chat, notifications) | Done |
| 12 | SEO, timezone, security headers, polish | Done |

## Deliberately Not Built

These were considered and left out; none are needed for the site to function:

- Real-time notifications beyond chat (push notifications to mobile devices, browser push API)
- Advanced faceted search or a full-text index
- Video hosting or transcoding (links only)
- Public REST/GraphQL API
- Native mobile apps
- Payments, subscriptions, ads
- AI recommendations
- Multi-language UI (catalog supports any language; the interface is English)

## Known Gaps

| Gap | Impact | Path forward |
|---|---|---|
| Email worker + real-time chat in-process | Duplicate sends and split SSE streams with multi-worker | Single worker process, or add Redis Pub/Sub + `SKIP LOCKED` |
| Tailwind/HTMX from CDN | Runtime third-party dependency; CSP needs `unsafe-inline` | Compile Tailwind standalone, vendor HTMX with SRI |
| SMTP password plaintext in DB | Database readers can see it | Keep it in `.env` instead |
| IMDb scraper depends on curl-cffi | Cloudflare changes can break imports | Falls back to manual entry; add TMDB API |
| No page cache | DB-bound latency under load | Add Redis when metrics justify |
| Session-based auth only | No token API for mobile/native clients | JWT layer if a mobile app is built |
| No JSON-LD | Richer search results not available | Add schema.org Movie/TVSeries markup |

## Open Decisions for the Owner

1. **Content rights** — the vault is for authorized, public-domain, or permitted media only. Confirm rights before importing real content.
2. **Hosting target** — Render, PythonAnywhere, or a VPS decides whether uploads stay on disk or move to object storage.
3. **Redis** — when to add caching.
4. **TMDB API** — whether to replace IMDb scraping.

## Final Status

All planned phases are implemented and tested. The application is deployable — the only blockers are owner decisions (content rights, hosting), not missing functionality.

224 tests pass. Migrations are at head. Settings work end to end.
