# MovieHub — Product Requirements

**Status:** Implemented — all planned phases complete, 301 tests passing  
**Last updated:** December 2026

## Overview

MovieHub is a community-driven movie and TV series discovery platform with content moderation, a points-based reputation system, and a secure vault for watch links. It supports invite-only or open registration, email verification, and admin control over all site behavior through a unified settings page.

## Problem Statement

Existing streaming platforms lack:
- Community-contributed watch links with moderation
- Member reputation and contribution incentives
- Fine-grained admin control over registration and rewards
- Proper vault link privacy (links revealed only after user interaction)
- Flexible registration modes (invite-only vs public)

## Target Audience

1. **Site Owners**: Run a niche or region-specific streaming aggregator with moderation and anti-spam controls
2. **Members**: Discover content, contribute vault links, earn points, build reputation
3. **Admins/Moderators**: Review submissions, approve vault links, manage users and taxonomies

## Core Features

### 1. Content Catalog
- Movies and TV series with seasons/episodes
- IMDb metadata import (title, description, poster, year, rating, cast, awards, box office)
- Taxonomies: genres, categories, languages, countries (many-to-many)
- Status workflow: Draft → Published / Archived
- Featured and Exclusive content flags
- SEO metadata per title

### 2. Secure Vault
- 2+ watch links per title (label + URL), hidden behind click-to-reveal
- Member submissions go to moderation queue unless auto-approve is granted
- Points rewarded on approval (configurable per contribution)
- Link types: IMDb, file, stream
- IMDb links are metadata only and are not shown in the download list; with no file/stream links the panel shows "No links to show yet" and signed-in users can suggest one
- Attribution: "Added by @username" per link

### 3. Registration & Access Control
- **Modes**: Invite-only (default) or public registration
- **Email verification**: optional, configurable; referral bonus deferred until verified
- **Admin approval queue**: every new account waits for admin decision
- **Invite system**: members spend points to invite others; inviter earns reward when invitee verifies email
- **Role-based access**: User, Editor, Admin, Super Admin
- **Auto-approve flag**: per-user setting to bypass vault moderation

### 4. Points & Reputation
- Ledger-based points system with idempotency (no double-credits)
- Sources: approved contributions, name changes (cost), invites (cost + reward)
- Leaderboard: all roles visible, sorted by current points balance
- Points balance shown on profile and leaderboard

### 5. Member Features
- **Favorites**: save movies/series for quick access
- **Watchlist**: queue titles to watch later
- **Ratings**: submit a 10–100 score, auto-approved and editable; comments are submitted for admin moderation
- **Profile**: display name (editable, costs points when configured), role badge, verification badge, points balance
- **Contributions**: submit vault links for any title

### 6. Admin Panel
- **Dashboard**: stats (movies, series, users, pending reviews/comments, contributions, vault links)
- **System settings**: one page for site name, base URL, registration mode, email verification, password length, points values, SMTP config, test-email action
- **Movies/Series**: CRUD, bulk actions, IMDb import
- **Taxonomies**: genres, categories, languages, countries
- **Users**: role changes, activation, auto-approve toggle
- **Moderation**: vault links queue (approve/reject), contributions queue, reviews and comments (pending queue, approved list, hide/delete with note)
- **Applications**: new account requests (approve/reject with note)
- **Mail log**: email outbox history (sent/failed/pending)
- **Audit log**: every admin action with actor, target, detail
- **Analytics**: views tracking per title

### 7. Email System
- **Worker**: background async SMTP sender with retry (3 attempts by default, `MOVIEHUB_EMAIL_MAX_RETRIES`)
- **Templates**: verification, password reset, invitation, test email
- **Outbox**: DB-persisted queue with status (pending/sent/failed)
- **Configuration**: mail-enabled flag, SMTP host/port/username/password, use-SSL, from-address, from-name, support-email (all editable in System settings)

### 8. Security & Compliance
- **CSRF protection**: every POST form
- **Rate limiting**: per-route limits via slowapi — sign-in `5/min;20/hr` per IP and per account, registration `3/hr` per IP, password reset `3/hr` (request) / `5/hr` (submit) per IP and account, sending messages `30/min;300/hr` per user, general default `120/min` per user or IP. Proxies are trusted only when listed in `MOVIEHUB_RATE_LIMIT_TRUSTED_PROXIES`; 429 responses carry `Retry-After` and a friendly HTML page or JSON body. Every policy and the general default are editable from the admin settings panel (persisted in `site_settings` as `rate_limit:<scope>` / `rate_limit_default`) and apply live, and 429 messages state the real wait ("Try again in 53 seconds.")
- **Login lockout**: 5 failures → 15-minute lockout (email-based)
- **Password hashing**: Argon2id
- **Session security**: HttpOnly, SameSite=Lax, HTTPS-only in production
- **CSP headers**: default-src 'self', script-src allows Tailwind/HTMX CDNs
- **Bot detection**: user-agent check on view tracking
- **Slug redirects**: old slugs → new slugs (catalog renames)

### 9. SEO & Performance
- **Meta descriptions**: unique per page (title, listing, search)
- **Sitemap**: `/sitemap.xml` (all published titles)
- **Robots.txt**: `/robots.txt`
- **View tracking**: visitor_id cookie, user-agent, timestamp
- **Timezone-aware display**: `MOVIEHUB_TIMEZONE` env var, converted in templates

## User Flows

### New Member Registration (Invite-Only)
1. Member sends invite link (costs points)
2. Invitee clicks link → sees registration form
3. Submits email, password, display name → lands in applications queue
4. Admin reviews application → approves/rejects with note
5. If approved + verification required: verification email sent → member clicks link → verified → inviter gets referral reward
6. If approved + no verification: account active immediately → inviter gets referral reward

### Contributing a Vault Link
1. Member visits `/contribute/`
2. Pastes IMDb URL + adds 2–10 watch links (label + URL pairs)
3. Submits → scrapes IMDb metadata, creates title as draft (or published if admin/auto-approve)
4. Vault links go to pending (or approved if admin/auto-approve)
5. Admin reviews in `/admin-panel/vault/` → approves → title published + member gets points

### Admin Changing Site Settings
1. Admin visits `/admin-panel/settings/`
2. Sees three sections: Site, Points & invitations, Email (SMTP)
3. Changes registration mode from invite-only → public
4. Enables email verification
5. Sets points-per-name-change to 100
6. Saves → change applied live (no restart needed)
7. Tests email → sends test message to their inbox

## Technical Constraints

- **Python 3.12+**, FastAPI, SQLAlchemy 2.x async
- **PostgreSQL** (production) / **SQLite** (dev/test)
- **No frontend build**: Jinja2 SSR, HTMX for partials, Tailwind CDN
- **Migrations**: Alembic only (no create_all at startup)
- **Environment**: 12-factor config via `MOVIEHUB_*` env vars
- **Secret key**: startup fails in production if still using dev placeholder
- **Email**: optional (site works without SMTP configured)
- **Rate limiting**: slowapi over `limits`; storage defaults to process-local `memory://` (set `MOVIEHUB_RATE_LIMIT_STORAGE_URI` to Redis for multiple workers). Endpoint budgets and the general default are configurable at runtime from the admin settings panel (stored in `site_settings`; no restart)
- **IMDb scraper**: sync, wrapped in `asyncio.to_thread`, failure falls back to manual fields

## Success Metrics

- **Engagement**: vault link submissions per week, approval rate
- **Retention**: invite acceptance rate, returning member ratio
- **Quality**: % of approved contributions vs rejected
- **Performance**: page load <2s, catalog search <500ms
- **Uptime**: health endpoint returns 200 (DB query succeeds)

## Out of Scope (Phase 1)

- Real-time notifications beyond SSE (e.g. push notifications)
- Advanced search (full-text, faceted filters beyond taxonomy)
- Streaming video hosting (links only, no uploads)
- Public API (admin panel only, no REST/GraphQL for external clients)
- Mobile apps (responsive web only)
- Payment processing (no paid plans, no ads)
- AI recommendations (manual featured content only)
- Multi-language UI (single-language English UI, catalog supports any language via taxonomy)

## Open Questions

1. **Content rights**: Site operates only with authorized, public-domain, or permitted media links — confirm before importing real content.
2. **Hosting target**: Render, PythonAnywhere, or VPS.
3. **Redis caching**: needed immediately, or wait until traffic justifies it?
4. **TMDB API**: will an API key be provided, or is IMDb scraping sufficient?

## References

- Stack decisions: `docs/ARCHITECTURE.md`
- Schema: `docs/DATABASE_SCHEMA.md`
- Implementation order: `docs/IMPLEMENTATION_PLAN.md`
- Testing strategy: `docs/TESTING.md`
