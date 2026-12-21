# MovieHub — Implementation Plan

**Last updated:** December 2026  
**Status:** Phases 1–12 complete (301 tests passing, 26 SSE)

## Overview

MovieHub was built incrementally in 12 phases, from empty repo to deployable platform. Each phase was self-contained with tests, and later phases built on earlier foundations.

## Phase 1 — Inspection & Planning

**Status:** ✓ Complete

- Inspected empty repo, chose stack (FastAPI + Jinja2, no frontend build)
- Wrote `docs/ARCHITECTURE.md`, `docs/PRD.md`, decided on SQLite-dev/PostgreSQL-prod
- Established conventions: async everywhere, Alembic-only migrations, no `create_all`

**Deliverables:** Architecture doc, project structure, tooling (uv, pytest)

## Phase 2 — Foundation

**Status:** ✓ Complete (6 tests)

- `app/core/config.py`: Settings with `MOVIEHUB_*` env vars, secret validation
- `app/core/database.py`: Async engine, SessionLocal, get_session dependency
- `app/core/templating.py`: Jinja2 instance, base layout, filter registration
- `app/main.py`: App factory, health endpoint, static mounts
- `app/templates/base.html`: Dark theme, Tailwind + HTMX CDNs, CSP headers
- Alembic init with async env

**Tests:** healthz returns 200, homepage renders, 404 page, static file serving

**Decisions:** SQLite for dev speed, Pydantic v2 for config, Starlette session middleware

## Phase 3 — Authentication

**Status:** ✓ Complete (18 tests)

- `app/models/user.py`: User model, Role enum (user/editor/admin/super_admin)
- `app/core/security.py`: Argon2id hashing, password validation, login lockout
- `app/dependencies/auth.py`: get_current_user, require_roles, CSRF helpers
- `app/routers/auth/accounts.py`: login, logout, register
- `app/routers/auth/password_reset.py`: forgot/reset password with tokens
- `app/scripts/create_admin.py`: CLI to bootstrap super_admin
- Session-based auth with 14-day expiry, CSRF on every POST

**Tests:** login success/failure, lockout after 5 attempts, CSRF missing → 403, role gates, password reset flow

**Decisions:** Sessions over JWT (simpler for SSR), 5-failure lockout (15min), Argon2id (time 2, mem 19456)

## Phase 4 — Movie CMS

**Status:** ✓ Complete (part of catalog tests)

- `app/models/catalog.py`: Movie, Genre, Category, Language, Country + join tables
- `app/services/media.py`: slugify, unique_slug, image_url (validated external image links)
- `app/routers/admin/movies.py`: List, create, edit, delete, IMDb import
- `app/routers/public/catalog.py`: Browse movies, filter by taxonomy
- `templates/admin/movie_form.html`: Full CRUD form with poster/backdrop URL fields
- `templates/public/movies_list.html`: Grid view with pagination
- `templates/public/movie_detail.html`: Detail page with cast, reviews, vault links
- Poster/backdrop stored as external HTTPS URLs (validated, no local uploads)

**Tests:** create movie, edit slug (redirects old URL), set poster URL, filter by genre, search

**IMDb import:** `app/scripts/import_imdb.py` scrapes via curl-cffi, saves metadata + taxonomies

## Phase 5 — TV Series

**Status:** ✓ Complete

- `app/models/catalog.py`: Series, Season, Episode + associations
- `app/routers/admin/series.py`: Series CRUD, season/episode management
- `app/routers/public/catalog.py`: Series browse + detail pages
- `templates/admin/series_form.html`: Series form with season/episode nested forms
- `templates/public/series_detail.html`: Seasons list, episode tables
- Reuses Movie patterns (taxonomies, external image URLs, status workflow)

**Tests:** create series with seasons/episodes, edit episode, delete season (cascades episodes)

## Phase 6 — Publishing & Moderation

**Status:** ✓ Complete

- `app/models/catalog.py`: Review, Comment models
- `app/routers/admin/moderation.py`: Moderate reviews and comments (pending queue, approved list, hide/delete, admin note)
- `app/routers/member/social.py`: Submit/update ratings (10–100, auto-approved, editable) and submit comments (pending moderation)
- `app/routers/public/catalog.py`: Display approved ratings/comments on detail pages, filtered by `is_hidden`
- Status workflow: Draft → Published → Archived (admin-controlled)
- Rating is an auto-approved `Review` row (`title=""`, `content=""`); comments start `is_approved=False` and wait for moderation
- Admin can hide or delete already-approved reviews/comments

**Tests:** submit/update rating → visible immediately, submit comment → pending moderation, admin approve → visible, admin hide/delete → hidden from detail pages

**Note:** Posts feature (blog) was removed in migration `5b2d30877920` — not needed for streaming platform

## Phase 7 — Admin Dashboard

**Status:** ✓ Complete

- `app/routers/admin/dashboard.py`: Stats cards (movies, series, users, pending counts)
- `app/routers/admin/taxonomies.py`: CRUD for genres, categories, languages, countries
- `app/routers/admin/users.py`: List, change role, activate/deactivate, auto-approve toggle
- `app/routers/admin/analytics.py`: View counts per title
- `app/models/analytics.py`: View model (visitor_id, user_agent, bot filtering)
- `app/models/audit.py`: AuditLog model, `log_action()` service
- `app/routers/admin/audit.py`: Audit log viewer
- `templates/admin/dashboard.html`: Stats grid, recent activity
- `templates/admin/partials/sidebar.html`: Two-level nav (desktop + mobile)

**Tests:** dashboard renders stats, role change persists, audit log records action, sidebar active state

**Bug fixed:** Dashboard link was active on every admin page (prefix-match bug) → `exact=true` for Dashboard

## Phase 8 — Member Features & Community

**Status:** ✓ Complete

- `app/models/community.py`: PointsLedger, Invitation, RegistrationApplication, Contribution
- `app/services/points.py`: credit, charge, reserve, release with idempotency
- `app/services/invitations.py`: new_invite_code, pay_pending_invite_rewards
- `app/routers/member/community.py`: Contribute form, my invites, favorites, watchlist
- `app/routers/community/leaderboard.py`: Points leaderboard (all roles visible)
- `app/routers/community/public_profile.py`: Member profile page
- `templates/member/contribute.html`: Upload form with IMDb URL + 2–10 links
- `templates/community/leaderboard.html`: Ranked list with role badges
- Points system: contribution approved (25 pts), invite cost (1000 pts), name change (cost configurable)

**Tests:** points credit/charge/reserve, idempotency prevents double-credit, invite accepted → reward deferred until verified, leaderboard includes admins

**Deferred reward:** Invitation reward held in `reward_amount` field until invitee verifies email

## Phase 9 — Secure Vault

**Status:** ✓ Complete (15 vault tests)

- `app/models/vault.py`: VaultLink model (movie_id/series_id, label, url, kind, status)
- `app/routers/admin/vault.py`: Moderation queue (approve/reject with note), direct link management
- `app/routers/member/community.py`: Unified `/contribute/` form (IMDb URL + 2–10 links)
- `templates/components/vault.html`: Click-to-reveal link list with attribution; IMDb links filtered out as metadata; visible when ≥2 links exist or to any signed-in user (suggestion form), otherwise hidden with "No links to show yet"
- `templates/admin/vault.html`: Moderation queue table
- `templates/public/movie_detail.html` / `series_detail.html`: Vault section (approved non-IMDb links only; gate lives in the vault component)
- Auto-approve flag: Users with `can_auto_approve=True` bypass moderation, instant publish + points

**Tests:** member upload → draft title + pending links, admin approve → published + points, min-2 rule rejects 0/1 links, auto-approve instant publish, suggest-link → pending, vault shows "No links to show yet" + suggest form for signed-in users with <2 links or only IMDb links

**Points reward:** `vaultlink:reward:{id}` idempotency key, credited on approval with configured amount

## Phase 10 — Email System & Settings

**Status:** ✓ Complete (part of auth/settings tests)

- `app/models/email.py`: EmailOutbox, EmailStatus
- `app/models/tokens.py`: EmailVerificationToken, PasswordResetToken
- `app/services/email.py`: render_email (Jinja), send_message (aiosmtplib)
- `app/services/email_worker.py`: Background task, polls outbox, retry with backoff
- `app/routers/auth/email_verification.py`: Verify email, resend verification
- `app/templates/emails/`: Verification, invitation, password reset, test email templates
- `app/models/site_settings.py`: SiteSetting key-value store
- `app/services/site_settings.py`: get_value, set_value, stored_overrides, apply_live, apply_stored
- `app/routers/admin/settings.py`: Unified settings page (site + points + SMTP)
- `templates/admin/settings.html`: Three sections, test-email action
- DB overrides hydrate live `Settings` singleton at startup + on save

**Tests:** settings save persists to DB, change registration mode → register page updates, password length change applies live, site name change shows on homepage

**Key feature:** All settings in one place, changes apply immediately (no restart), survive restarts (DB-persisted)

## Phase 11 — Social System (Friends, Messaging, Real-Time Chat)

**Status:** ✓ Complete (22 tests)

- `app/models/friends.py`: FriendRequest, Friendship, UserBlock
- `app/models/messaging.py`: Conversation, ConversationMember, Message, MessageDeletion, Notification, UserReport
- `app/services/social_permissions.py`: can_view_member, is_blocked, can_message, privacy_of
- `app/services/friends.py`: send/accept/reject/cancel requests, remove_friend, reciprocal handling
- `app/services/messaging.py`: get_or_create_conversation, send_message, load_history, mark_read, mute/unmute, delete_for_me
- `app/services/notifications.py`: create_notification, unread_count, mark_read
- `app/services/presence.py`: In-process presence registry + DB last_seen persistence + `is_online_live` (90s TTL)
- `app/core/events.py`: EventDispatcher protocol, InMemoryDispatcher, publish_event (transactional outbox + in-process publish)
- `app/routers/community/members.py`: Member directory (paginated, search, online/friend/block state)
- `app/routers/community/social_friends.py`: Friends/requests/blocked lists + POST actions
- `app/routers/community/messages.py`: Inbox, conversation, history, search, mute/unmute, mark-read
- `app/routers/community/social_settings.py`: Privacy settings (everyone/friends_only/nobody)
- `app/routers/community/notifications.py`: List, unread count, mark-read
- `app/routers/community/events.py`: SSE stream GET /api/events/stream (cookie auth, Last-Event-ID replay, heartbeat)
- `app/routers/community/api_messages.py`: HTTP mutations POST /api/messages/* (send/edit/delete/reactions/typing/read/presence/sync)
- `app/routers/admin/social_moderation.py`: Reported messages queue
- `app/static/js/chat.js`: EventSource + fetch client, reconnect w/ Last-Event-ID, typing, receipts, scroll, composer, one live stream per tab
- Presence: in-process dispatcher + 90s TTL (`presence.is_online_live`), no separate client file
- `templates/community/`: members, friends, friend_requests, blocked_users, social_settings, notifications
- `templates/messaging/`: inbox, conversation, search
- `templates/admin/social_reports.html`: Admin moderation queue
- Migration `f80dcd6777d3`: All social tables
- Migration `f81e9a2b6c4d5`: user_reports table
- Migration `e2d4c8f7a1b3e5d9`: message_reactions + message_events + message columns (applied)

**Tests:** send/accept/reject/cancel/remove, block overrides all, everyone/friends_only/nobody + immediate effect, conversation create/reuse, send/persist/paginate, search+privacy, mute persists, mark-read cursor, notifications, unauthorized access, admin moderation audits

**SSE + HTTP REST:** Auto-connect via `EventSource` on `/messages/` pages, authenticated via cookie session, `message.new/edit/deleted/reaction/read/ack/typing`, `presence.change`, `friend.request/accepted`, `notification.new`, heartbeat `: ping` every 15s, reconnect w/ `Last-Event-ID` replay, mutations via `fetch()` + JSON body (CSRF token)

**Deployment constraint:** SSE dispatcher is in-process → **single app worker** required for real-time. Multi-worker broadcasting needs Redis Pub/Sub (not implemented).

## Phase 12 — SEO & Polish

**Status:** ✓ Complete

- `app/routers/seo.py`: robots.txt, sitemap.xml (all published titles)
- `app/core/templating.py`: meta_description helper (unique per page, 50–155 chars)
- `app/models/redirect.py`: SlugRedirect (old slug → new slug)
- Timezone handling: `local_dt` filter, `MOVIEHUB_TIMEZONE` env var
- `app/models/analytics.py`: View tracking with bot filtering
- Security headers: CSP, X-Frame-Options, HSTS, etc.
- 404 error page

**Tests:** sitemap includes published titles, slug change redirects, timezone conversion

## Current State

**Test suite:** 301 tests passing (26 social + 26 SSE + 30 rate-limit), ~108s  
**Lines of code:** ~16,800 (app + tests)  
**Migrations:** 21 (head `e2d4c8f7a1b3e5d9`)  
**Templates:** 79 HTML + 6 TXT (public, auth, member, community, messaging, admin, errors, emails, macros, components)

**Deployed:** No (local dev only)  
**Production-ready:** Yes (except content rights confirmation, hosting decision)

## Known Limitations

1. **Email worker + real-time chat in-process:** For multi-worker deployments (gunicorn -w 4), email worker can send duplicates and SSE connections split across workers (live events won't cross them). Run one app process, or add Redis Pub/Sub for the SSE dispatcher + `SELECT … FOR UPDATE SKIP LOCKED` for email.
2. **No Redis caching:** Page load times depend on DB query speed; cache layer deferred until traffic justifies it
3. **IMDb scraper fragile:** Cloudflare blocks can break scraping; fallback to manual fields, or add TMDB API
4. **No JSON-LD:** Structured data for SEO (schema.org Movie/TVSeries) not implemented
5. **Session-based auth:** No token refresh, no mobile app support (SSR only)
6. **CSP allows unsafe-inline:** Templates use inline `<script>` and `onclick=`; for stricter CSP, move JS to external files
7. **Tailwind CDN:** Production should compile Tailwind (standalone CLI) and vendor HTMX with SRI hash
8. **Rate-limit storage is in-process:** `memory://` resets on restart and each worker keeps its own buckets; set `MOVIEHUB_RATE_LIMIT_STORAGE_URI` to Redis before scaling past one worker

## Future Phases (Not Started)

### Phase 13 — Testing & Quality
- Increase test coverage to 90%
- Add integration tests (playwright/selenium for e2e)
- Property-based testing for points calculations
- Load testing (locust, k6)

### Phase 14 — Performance & Caching
- Redis for session store + page cache
- CDN for static assets + posters
- Database query optimization (eager loading, index tuning)
- Image thumbnails via a CDN or external image service (no Pillow in the app)

### Phase 15 — Advanced Features
- Multi-worker real-time (Redis Pub/Sub for the SSE dispatcher)
- Advanced search (PostgreSQL full-text, faceted filters)
- User recommendations (collaborative filtering)
- Multi-language UI (i18n via Babel)
- Public API (REST/GraphQL for external clients)
- Mobile apps (React Native, Flutter)

### Phase 16 — DevOps & Deployment
- docker-compose for the full local stack (the production `Dockerfile` already exists)
- CI/CD (GitHub Actions, automated tests + deploy)
- Monitoring (Sentry, Prometheus)
- Backups (daily PostgreSQL dump to S3)
- Log aggregation (ELK, Loki)

## Build Order Rationale

1. **Foundation first:** Config, DB, auth before features (can't build CRUD without DB)
2. **Catalog before community:** Members need content to interact with
3. **Auth before admin:** Admin panel requires role gates
4. **Points before vault:** Vault rewards use points ledger
5. **Email last:** Not needed for core functionality, can add after features work
6. **SEO polish:** Meta descriptions, sitemap, redirects after content exists

## Migration Order

```
486c044f2c2e (users)
  → 3194a99859cc (catalog)
  → 97c139f6759e (series/seasons/episodes)
  → 77eabeda3cf5 (posts/comments/favorites/watchlists/reviews)
  → 5b2d30877920 (remove posts)
  → 0e20a4767de8 (IMDb metadata)
  → a1b2c3d4e5f6 (audit/slug_redirects)
  → b7c8d9e0f1a2 (views)
  → c3d4e5f6a7b8 (widen box_office)
  → d4e5f6a7b8c9 (verification/points columns)
  → e5f6a7b8c9d0 (email_outbox/tokens)
  → f6a7b8c9d0e1 (community tables)
  → 9b777277189c (vault_links/auto_approve)
  → a7b8c9d0e1f3 (site_settings)
  → b8c9d0e1f2a4 (invitation reward_amount)
  → c9d0e1f2a3b4 (points note, drop lifetime)
  → d0e1f2a3b4c5 (review/comment moderation)
  → 036cc075c39f (avatar fields on users)
  → f80dcd6777d3 (social system tables)
  → f81e9a2b6c4d5 (user_reports)
  → e2d4c8f7a1b3e5d9 (message_reactions, message_events, reply/edit/delete columns)
```

**Head:** `e2d4c8f7a1b3e5d9`

## Key Decisions Log

| Decision | Rationale | Alternatives Considered |
|----------|-----------|-------------------------|
| Async SQLAlchemy | FastAPI is async, blocking DB calls kill concurrency | Sync SQLAlchemy + thread pool (slower) |
| SQLite dev / PostgreSQL prod | SQLite zero-setup for dev, PostgreSQL for production scale | PostgreSQL everywhere (harder onboarding) |
| Jinja2 SSR | Simpler than SPA, faster first load, SEO-friendly | React/Vue SPA (needs build, API layer) |
| Tailwind CDN | No build step, instant iteration | Compiled Tailwind (faster prod, needs Node or CLI) |
| Session auth | No token refresh complexity, works with SSR | JWT (better for mobile apps, not needed yet) |
| Argon2id | Modern, memory-hard, resists GPU attacks | bcrypt (older, still fine), scrypt (less library support) |
| Points ledger | Immutable audit trail, prevents drift | Balance column only (loses history) |
| Idempotency keys | Retries can't double-credit | No retry, or manual reconciliation |
| DB-persisted settings | Survives restarts, multi-worker consistency | Env-only (requires redeploy to change) |
| Admin-editable rate limits | Every policy + default configurable live from the settings panel, no restart | Restart per tweak, or editing decorators |
| curl-cffi for IMDb | Bypasses Cloudflare TLS fingerprinting | requests (blocked), httpx (blocked), Selenium (heavy) |
| In-process email worker | No Celery/RQ dependency, simpler deploy | Celery + Redis (more robust, more infra) |

## Testing Philosophy

- **Each phase has tests:** No phase ships without green tests
- **Integration over unit:** TestClient hits real routes, real DB (temp SQLite)
- **Factories:** Seed helpers reduce boilerplate
- **Regression tests:** Every bug fix gets a test that would have caught it
- **No mocks (except external):** IMDb scraper mocked, everything else real

## References

- Product requirements: `docs/PRD.md`
- Architecture: `docs/ARCHITECTURE.md`
- Schema: `docs/DATABASE_SCHEMA.md`
- Design system: `docs/DESIGN_SYSTEM.md`
- Testing: `docs/TESTING.md`
