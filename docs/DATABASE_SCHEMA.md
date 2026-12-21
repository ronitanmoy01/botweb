# MovieHub — Database Schema

**Last updated:** December 2026  
**Migration head:** `e2d4c8f7a1b3e5d9` | **Tests:** 301 passing

All tables generally use:
- `CHAR(32)` for IDs (lowercase hex UUIDs without hyphens) — exceptions: `message_events.id` is an autoincrement `INTEGER`, `site_settings.key` is the `VARCHAR(64)` PK, and `conversation_members`/`message_deletions` use composite primary keys
- `DATETIME` for timestamps (naive UTC in DB, converted to display timezone in templates)
- `VARCHAR(320)` for email addresses (RFC 5321 max)
- `is_active`/`is_approved`/`is_featured` flags default `False`

## Core Tables

### users
Member accounts, roles, points ledger balance.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| email | VARCHAR(320) | UNIQUE, NN | Lowercased |
| password_hash | VARCHAR(255) | NN | Argon2id |
| display_name | VARCHAR(100) | NN | Shown on leaderboard, reviews, vault links |
| role | VARCHAR(32) | NN | user/editor/admin/super_admin |
| is_active | BOOLEAN | NN | Admin can deactivate |
| email_verified_at | DATETIME | NULL | NULL = unverified |
| points_balance | INTEGER | NN, default 0 | Available points |
| points_reserved | INTEGER | NN, default 0 | Held (invites not yet joined) |
| can_auto_approve | BOOLEAN | NN, default False | Bypass vault moderation |
| avatar_url | VARCHAR(2048) | NULL | External HTTPS avatar URL (no local storage) |
| avatar_source | VARCHAR(32) | NULL | custom_url / gravatar / dicebear / google |
| avatar_updated_at | DATETIME | NULL | Last avatar change |
| created_at | DATETIME | NN | |
| updated_at | DATETIME | NN | |

**Indexes:** email (unique). Other tables index their FKs and common filters as noted below.

---

### movies
Movie catalog with IMDb metadata.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| title | VARCHAR(200) | NN | Display title |
| original_title | VARCHAR(200) | NN | Original-language title |
| slug | VARCHAR(220) | UNIQUE, NN | URL-safe |
| release_year | INTEGER | NULL | |
| runtime_minutes | INTEGER | NULL | |
| rating | FLOAT | NULL | IMDb rating (0–10) |
| imdb_votes | INTEGER | NULL | Vote count |
| metascore | INTEGER | NULL | Metacritic |
| box_office | VARCHAR(300) | NN, default '' | Comma-separated worldwide/USA/opening |
| awards | VARCHAR(300) | NN, default '' | Oscar wins/nominations |
| directors | TEXT | NN, default '' | Comma-separated names |
| writers | TEXT | NN, default '' | Comma-separated names |
| actors | TEXT | NN, default '' | Comma-separated names |
| age_rating | VARCHAR(16) | NN, default '' | PG, PG-13, R, etc. |
| short_description | VARCHAR(500) | NN, default '' | One-line tagline |
| description | TEXT | NN, default '' | Full plot |
| poster_path | VARCHAR(255) | NULL | External HTTPS image URL |
| backdrop_path | VARCHAR(255) | NULL | External HTTPS image URL |
| trailer_url | VARCHAR(500) | NULL | YouTube embed |
| status | VARCHAR(16) | NN, default 'draft' | draft/published/archived |
| is_featured | BOOLEAN | NN, default False | Homepage hero |
| is_exclusive | BOOLEAN | NN, default False | Exclusive section |
| published_at | DATETIME | NULL | When moved to published |
| seo_title | VARCHAR(200) | NN, default '' | Falls back to title |
| seo_description | VARCHAR(300) | NN, default '' | Auto-generated if blank |
| created_at | DATETIME | NN | |
| updated_at | DATETIME | NN | |

**Indexes:** slug (unique), status, is_featured, is_exclusive, release_year

---

### series
TV series catalog (seasons/episodes are children).

Columns identical to `movies` except:
- `creators` TEXT (NN, default '') instead of `directors` (series-specific field)
- `directors` still present (episode directors)

**Indexes:** Same as movies

---

### seasons
Series → Seasons (1:N).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| series_id | CHAR(32) | FK(series), NN | CASCADE on delete |
| number | INTEGER | NN | Season number (1-based) |
| title | VARCHAR(200) | NN | "Season 1" or custom name |
| description | TEXT | NN, default '' | |
| release_year | INTEGER | NULL | |
| created_at | DATETIME | NN | |
| updated_at | DATETIME | NN | |

**Indexes:** series_id, (series_id, number) unique

---

### episodes
Seasons → Episodes (1:N).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| season_id | CHAR(32) | FK(seasons), NN | CASCADE on delete |
| number | INTEGER | NN | Episode number (1-based) |
| title | VARCHAR(200) | NN | |
| description | TEXT | NN, default '' | |
| runtime_minutes | INTEGER | NULL | |
| air_date | DATETIME | NULL | |
| created_at | DATETIME | NN | |
| updated_at | DATETIME | NN | |

**Indexes:** season_id, (season_id, number) unique

---

## Taxonomies

All follow the same schema:

### genres, categories, languages, countries

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| name | VARCHAR(100) | UNIQUE, NN | Display name |
| slug | VARCHAR(120) | UNIQUE, NN | URL-safe |
| description | TEXT | NN, default '' | |
| sort_order | INTEGER | NN, default 0 | Admin-controlled order |
| is_active | BOOLEAN | NN, default True | Admin can hide |
| image_path | VARCHAR(255) | NULL | (categories only) |

**Indexes:** slug (unique), is_active, sort_order

**Join tables (many-to-many):**
- `movie_genres`, `movie_categories`, `movie_languages`, `movie_countries`
- `series_genres`, `series_categories`, `series_languages`, `series_countries`

Each: `(movie_id|series_id, taxonomy_id)` PK, both FK CASCADE

---

## Community & Reputation

### points_ledger
Immutable log of every points transaction.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| user_id | CHAR(32) | FK(users), NN | CASCADE on delete |
| delta | INTEGER | NN | +N (credit) or -N (charge) |
| balance_after | INTEGER | NN | Snapshot after this row |
| reason | VARCHAR(64) | NN | Enum: contribution_approved, invitee_joined, name_change |
| reference_type | VARCHAR(32) | NN, default '' | contribution/invitation/name_change |
| reference_id | CHAR(32) | NULL | ID of the contribution/invitation |
| idempotency_key | VARCHAR(191) | UNIQUE, NN | Prevents double-credit on retry |
| created_at | DATETIME | NN | |

**Indexes:** user_id, idempotency_key (unique), (user_id, created_at)

---

### invitations
Member-to-member invite codes.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| code_hash | VARCHAR(64) | UNIQUE, NN | SHA256 of 32-byte token |
| invited_by | CHAR(32) | FK(users), NN | CASCADE on delete |
| invitee_email | VARCHAR(320) | NN | Lowercased |
| status | VARCHAR(16) | NN, default 'pending' | pending/accepted/revoked/expired |
| points_reserved | INTEGER | NN, default 0 | Held until joined |
| reward_amount | INTEGER | NULL | Reward owed on verification |
| expires_at | DATETIME | NN | Hours configurable in settings |
| accepted_at | DATETIME | NULL | |
| created_at | DATETIME | NN | |

**Indexes:** code_hash (unique), invited_by, invitee_email, status

---

### registration_applications
Admin approval queue for new accounts.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| email | VARCHAR(320) | UNIQUE, NN | |
| display_name | VARCHAR(100) | NN | |
| password_hash | VARCHAR(255) | NN | Pre-hashed, copied to user on approval |
| invite_id | CHAR(32) | FK(invitations), NULL | SET NULL on delete |
| status | VARCHAR(16) | NN, default 'pending' | pending/approved/rejected |
| decided_by | CHAR(32) | FK(users), NULL | SET NULL on delete |
| decision_note | VARCHAR(500) | NN, default '' | Reason for decision |
| decided_at | DATETIME | NULL | |
| user_id | CHAR(32) | FK(users), NULL | SET NULL on delete (created user) |
| created_at | DATETIME | NN | |

**Indexes:** email (unique), status, invite_id

---

### contributions
Member submissions of vault links or metadata (deprecated in favor of vault_links unified flow).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| user_id | CHAR(32) | FK(users), NN | CASCADE on delete |
| title | VARCHAR(200) | NN | Submission title |
| description | TEXT | NN | |
| payload | TEXT | NN | JSON blob |
| status | VARCHAR(16) | NN, default 'pending' | pending/approved/rejected |
| points_reward | INTEGER | NN, default 0 | Set when approved |
| reviewed_by | CHAR(32) | FK(users), NULL | SET NULL on delete |
| review_note | VARCHAR(500) | NN, default '' | |
| reviewed_at | DATETIME | NULL | |
| created_at | DATETIME | NN | |

**Indexes:** user_id, status, (status, created_at)

---

### vault_links
Secure watch links per movie/series, moderated by admins.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| movie_id | CHAR(32) | FK(movies), NULL | CASCADE on delete (exactly one of movie/series set) |
| series_id | CHAR(32) | FK(series), NULL | CASCADE on delete |
| url | VARCHAR(500) | NN | Watch link |
| label | VARCHAR(100) | NN | "1080p", "Server 2", etc. |
| kind | VARCHAR(16) | NN | imdb/file/stream |
| added_by | CHAR(32) | FK(users), NN | CASCADE on delete |
| status | VARCHAR(16) | NN, default 'pending' | pending/approved/rejected |
| points_reward | INTEGER | NN, default 0 | Configurable per contribution |
| reviewed_by | CHAR(32) | FK(users), NULL | SET NULL on delete |
| review_note | VARCHAR(500) | NN, default '' | |
| reviewed_at | DATETIME | NULL | |
| created_at | DATETIME | NN | |

**Indexes:** status, movie_id, series_id, added_by, (status, created_at)

**CHECK:** `(movie_id IS NULL) != (series_id IS NULL)` (exactly one set)

---

## Social Features

**Friends, real-time messaging, member directory, and notifications.** Migration `f80dcd6777d3` adds the social tables + `users.message_privacy`; follow-up `f81e9a2b6c4d5` adds `user_reports`; `e2d4c8f7a1b3e5d9` adds `message_reactions`, `message_events`, and the reply/edit/delete-for-everyone columns on `messages`.

**Conventions**: All `created_at` / `*_at` columns are `TIMESTAMP WITHOUT TIME ZONE` (naive UTC). Every service writes `datetime.now(timezone.utc).replace(tzinfo=None)` via a `_utcnow()` helper. Writing an aware datetime raises `can't subtract offset-naive and offset-aware datetimes` on Postgres — this was a real 500 on `POST /friends/accept/`.

### friend_requests

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | CHAR(32) | PK | |
| requester_id | CHAR(32) | FK(users), NN, indexed | |
| recipient_id | CHAR(32) | FK(users), NN, indexed | |
| status | VARCHAR(16) | NN, default 'pending', indexed | pending/accepted/rejected/canceled |
| created_at | DATETIME | NN | server default now() |
| decided_at | DATETIME | NULL | naive UTC |

`CHECK requester_id != recipient_id`, `UNIQUE (requester_id, recipient_id)`. One row per pair; reciprocity resolved in service by accepting, not inserting a second row.

### friendships

Canonical ordered pair — always exactly one row per pair.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | CHAR(32) | PK | |
| user_a_id | CHAR(32) | FK(users), NN, indexed | |
| user_b_id | CHAR(32) | FK(users), NN, indexed | |
| created_at | DATETIME | NN | server default now() |

`CHECK user_a_id < user_b_id`, `UNIQUE (user_a_id, user_b_id)`. Services sort IDs before writing.

### user_blocks

| Column | Type | Constraints | Notes |
|---|---|---|---|
| blocker_id | CHAR(32) | FK(users), NN, indexed | |
| blocked_id | CHAR(32) | FK(users), NN, indexed | |
| created_at | DATETIME | NN | server default now() |

`CHECK blocker_id != blocked_id`, `UNIQUE (blocker_id, blocked_id)`. Blocking removes friendship, cancels pending requests in both directions, checked before every send.

### user_presence

| Column | Type | Constraints | Notes |
|---|---|---|---|
| user_id | CHAR(32) | PK FK(users) | one row per user |
| is_online | BOOLEAN | NN, default False | |
| last_seen_at | DATETIME | NULL | naive UTC |
| updated_at | DATETIME | NN | server default now() |

Written on SSE stream connect/disconnect and the throttled `POST /api/messages/presence` heartbeat. Online is computed by `presence.is_online_live()`: a live dispatcher connection OR `last_seen_at` within `PRESENCE_GRACE_SECONDS = 90`, so a crashed process cannot leave a user online. Single-process view — see deployment note in ARCHITECTURE.md.

### conversations

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | CHAR(32) | PK | |
| user_a_id | CHAR(32) | FK(users), NN, indexed | |
| user_b_id | CHAR(32) | FK(users), NN, indexed | |
| created_at | DATETIME | NN, indexed | server default now() |
| last_message_at | DATETIME | NULL, indexed | inbox sort |

`CHECK user_a_id < user_b_id`, `UNIQUE (user_a_id, user_b_id)`. Two users initiating at the same instant create one conversation.

### conversation_members

Exactly two rows per conversation. Per-user state lives here.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| conversation_id | CHAR(32) | FK(conversations), NN, indexed | CASCADE |
| user_id | CHAR(32) | FK(users), NN, indexed | CASCADE |
| muted | BOOLEAN | NN, default False | suppresses new-message notifications |
| last_read_message_id | CHAR(32) | FK(messages) SET NULL, indexed | read cursor |
| last_read_at | DATETIME | NULL | naive UTC |
| joined_at | DATETIME | NN | server default now() |

`UNIQUE (conversation_id, user_id)`.

### messages

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | CHAR(32) | PK | |
| conversation_id | CHAR(32) | FK(conversations), NN, indexed | CASCADE |
| sender_id | CHAR(32) | FK(users), NN, indexed | CASCADE |
| content | TEXT | NN | max 4000 chars (Pydantic) |
| client_msg_id | VARCHAR(64) | NULL, indexed | client-generated idempotency key |
| created_at | DATETIME | NN, indexed | server default now() |
| delivered_at | DATETIME | NULL | naive UTC, set when the recipient has a live SSE connection at send time |
| reply_to_message_id | CHAR(32) | FK(messages) SET NULL, NULL | quoted reply target (added by `e2d4c8f7a1b3e5d9`) |
| edited_at | DATETIME | NULL | naive UTC, set on edit (added by `e2d4c8f7a1b3e5d9`) |
| deleted_for_all_at | DATETIME | NULL | delete-for-everyone; content blanked (added by `e2d4c8f7a1b3e5d9`) |

`UNIQUE (sender_id, client_msg_id)` (idempotent retries). Composite index `(conversation_id, created_at)` backs history pagination.

### message_deletions

| Column | Type | Constraints | Notes |
|---|---|---|---|
| message_id | CHAR(32) | FK(messages), NN, indexed | CASCADE |
| user_id | CHAR(32) | FK(users), NN, indexed | CASCADE |
| deleted_at | DATETIME | NN | server default now() |

`UNIQUE (message_id, user_id)`. One row hides that copy for that user; other participant keeps theirs.

### message_reactions

Added by `e2d4c8f7a1b3e5d9`.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | CHAR(32) | PK | |
| message_id | CHAR(32) | FK(messages), NN, indexed | CASCADE |
| user_id | CHAR(32) | FK(users), NN, indexed | CASCADE |
| emoji | VARCHAR(8) | NN | allowlisted in `REACTION_EMOJIS` |
| created_at | DATETIME | NN | server default now() |

`UNIQUE (message_id, user_id, emoji)` (`uq_message_reaction`).

### message_events

The transactional outbox and the single SSE event-ID namespace. One row per **recipient**; written in the same transaction as the domain change, so replay is exact and ordered.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | INTEGER | PK, autoincrement | this is the SSE `id:` value |
| kind | VARCHAR(32) | NN | message.new / message.ack / message.edit / message.deleted / message.reaction / message.read / message.delivered |
| dedupe_key | VARCHAR(191) | UNIQUE, NN, indexed | prevents double-publish on retries |
| recipient_id | CHAR(32) | FK(users), NN, indexed | CASCADE |
| conversation_id | CHAR(32) | FK(conversations), NULL, indexed | CASCADE |
| payload | JSON | NN | event body sent as SSE `data:` |
| created_at | DATETIME | NN, indexed | server default now() |

Composite index `(recipient_id, id)` serves `Last-Event-ID` replay (`WHERE id > :last AND recipient_id = :me`). Typing and presence are never stored here and carry no `id:`, so they are never replayed.

### notifications

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | CHAR(32) | PK | |
| recipient_id | CHAR(32) | FK(users), NN, indexed | CASCADE |
| actor_id | CHAR(32) | FK(users) SET NULL | nullable |
| type | VARCHAR(64) | NN | friend_request_received / friend_request_accepted / new_message |
| payload | TEXT | NN, default '{}' | JSON string |
| is_read | BOOLEAN | NN, default False | |
| created_at | DATETIME | NN, indexed | server default now() |

Composite index `(recipient_id, is_read)` serves the unread badge.

### message_reports

| Column | Type | Constraints | Notes |
|---|---|---|---|
| id | CHAR(32) | PK | |
| reporter_id | CHAR(32) | FK(users), NN, indexed | CASCADE |
| message_id | CHAR(32) | FK(messages), NN, indexed | CASCADE |
| reason | VARCHAR(500) | NN | |
| status | VARCHAR(16) | NN, default 'pending', indexed | pending/resolved/dismissed |
| reviewed_by | CHAR(32) | FK(users) SET NULL | nullable |
| review_note | VARCHAR(500) | NN, default '' | |
| created_at | DATETIME | NN, indexed | server default now() |
| reviewed_at | DATETIME | NULL | naive UTC |

`UNIQUE (message_id, reporter_id)` — one report per message per reporter.

### user_reports

Same shape as `message_reports`, except `reported_user_id` instead of `message_id` and no unique constraint (a reporter may re-report the same member after a dismissal).

### users.message_privacy

Added by `f80dcd6777d3`: `VARCHAR(16)`, server default `'everyone'`. Values: `everyone` / `friends_only` / `nobody`. Read on every send.

### favorites
Member's saved titles.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| user_id | CHAR(32) | FK(users), NN | CASCADE on delete |
| movie_id | CHAR(32) | FK(movies), NULL | CASCADE on delete (exactly one of movie/series set) |
| series_id | CHAR(32) | FK(series), NULL | CASCADE on delete |
| created_at | DATETIME | NN | |

**Indexes:** user_id, (user_id, movie_id) unique, (user_id, series_id) unique

---

### watchlists
Member's queue of titles to watch later.

Schema identical to `favorites`.

---

### reviews
One row per user per title. A rating submission writes `rating` with `title=""`/`content=""` and `is_approved=True`, so ratings are visible immediately and editable; admins can still hide or delete an approved row.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| user_id | CHAR(32) | FK(users), NN | CASCADE on delete |
| movie_id | CHAR(32) | FK(movies), NULL | CASCADE on delete (exactly one of movie/series set) |
| series_id | CHAR(32) | FK(series), NULL | CASCADE on delete |
| rating | FLOAT | NN | 10–100 (community rating scale) |
| title | VARCHAR(200) | NN | Review headline; empty for a bare rating |
| content | TEXT | NN | Full review text; empty for a bare rating |
| is_approved | BOOLEAN | NN, default False | Ratings insert `True`; admin moderation can hide/delete |
| created_at | DATETIME | NN | |
| updated_at | DATETIME | NN | |

**Indexes:** user_id, movie_id, series_id, is_approved, (user_id, movie_id) unique, (user_id, series_id) unique

---

### comments
Nested comments on movies/series (admin-moderated).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| content | TEXT | NN | |
| author_id | CHAR(32) | FK(users), NN | CASCADE on delete |
| movie_id | CHAR(32) | FK(movies), NULL | CASCADE on delete (exactly one of movie/series set) |
| series_id | CHAR(32) | FK(series), NULL | CASCADE on delete |
| parent_id | CHAR(32) | FK(comments), NULL | CASCADE on delete (NULL = top-level) |
| is_approved | BOOLEAN | NN, default False | |
| created_at | DATETIME | NN | |
| updated_at | DATETIME | NN | |

**Indexes:** author_id, movie_id, series_id, parent_id, is_approved

---

## Admin & Operations

### audit_logs
Every admin action (immutable).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| actor_email | VARCHAR(320) | NN | Email snapshot (user may be deleted) |
| action | VARCHAR(64) | NN | approve_application, approve_vault_link, change_role, etc. |
| target | VARCHAR(255) | NN | Email or title of affected entity |
| detail | VARCHAR(500) | NN | JSON or free text |
| created_at | DATETIME | NN | |

**Indexes:** actor_email, created_at, (actor_email, created_at)

---

### site_settings
Key-value store for runtime-editable settings (site name, points values, SMTP config).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| key | VARCHAR(64) | PK | registration_mode, points_per_vault_link, etc. |
| value | VARCHAR(500) | NN | Stringified (bool="true"/"false", int=decimal) |
| updated_at | DATETIME | NN | |

**Keys in use:**
- `registration_mode` (public/invite_only)
- `require_email_verification` (true/false)
- `points_per_vault_link` (int)
- `points_per_approved_title` (int)
- `points_per_invited_member` (int)
- `points_per_verified_referral` (int)
- `points_per_name_change` (int)
- `invitation_expiry_hours` (int)
- `min_password_length` (int)
- `site_name` (string)
- `app_base_url` (string)
- `mail_enabled` (true/false)
- `smtp_host`, `smtp_port`, `smtp_username`, `smtp_password`, `smtp_use_ssl` (SMTP config)
- `mail_from_address`, `mail_from_name`, `support_email` (email metadata)

---

### email_outbox
Outgoing email queue (processed by background worker).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| recipient | VARCHAR(320) | NN | |
| subject | VARCHAR(255) | NN | |
| template_name | VARCHAR(100) | NN | email_verification, invitation, password_reset, password_changed, test_email |
| template_data | TEXT | NN | JSON blob for Jinja |
| status | VARCHAR(16) | NN, default 'pending' | pending/processing/sent/failed |
| attempt_count | INTEGER | NN, default 0 | Retry counter |
| max_attempts | INTEGER | NN, default 3 | Gives up after this (from MOVIEHUB_EMAIL_MAX_RETRIES) |
| last_error | TEXT | NN, default '' | Exception message |
| next_retry_at | DATETIME | NULL | Exponential backoff |
| dedupe_key | VARCHAR(191) | NULL | Caller-supplied idempotency key (unique) |
| created_at | DATETIME | NN | |
| sent_at | DATETIME | NULL | |

**Indexes:** status, next_retry_at, dedupe_key (unique where not null)

---

### email_verification_tokens
One-time tokens for email verification (24h expiry).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| user_id | CHAR(32) | FK(users), NN | CASCADE on delete |
| token_hash | VARCHAR(64) | UNIQUE, NN | SHA256 |
| expires_at | DATETIME | NN | 24 hours from creation |
| used_at | DATETIME | NULL | NULL = still valid |
| created_at | DATETIME | NN | |

**Indexes:** token_hash (unique), user_id

---

### password_reset_tokens
One-time tokens for password reset (30 minutes by default, `MOVIEHUB_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES`).

Schema identical to `email_verification_tokens`.

---

### slug_redirects
Old slugs → new slugs (catalog title renames).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| kind | VARCHAR(16) | NN | movie/series |
| old_slug | VARCHAR(255) | UNIQUE, NN | |
| target_id | CHAR(32) | NN | Current movie/series ID |

**Indexes:** old_slug (unique), target_id

---

### views
View tracking (visitor_id cookie, bot-filtered).

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | CHAR(32) | PK | |
| visitor_id | VARCHAR(64) | NN | Cookie or generated UUID |
| movie_id | CHAR(32) | FK(movies), NULL | CASCADE on delete (at most one set) |
| series_id | CHAR(32) | FK(series), NULL | CASCADE on delete |
| episode_id | CHAR(32) | FK(episodes), NULL | CASCADE on delete |
| user_agent | VARCHAR(500) | NN | For bot detection |
| created_at | DATETIME | NN | |

**Indexes:** visitor_id, movie_id, series_id, episode_id, created_at

---

## Migration History

| Revision | Description | Down Revision |
|----------|-------------|---------------|
| 486c044f2c2e | Add users table | None |
| 3194a99859cc | Add catalog tables (movies, genres, categories, languages, countries) | 486c044f2c2e |
| 97c139f6759e | Add series, seasons, episodes, associations | 3194a99859cc |
| 77eabeda3cf5 | Add posts (removed), comments, favorites, watchlists, reviews | 97c139f6759e |
| 5b2d30877920 | Remove posts table | 77eabeda3cf5 |
| 0e20a4767de8 | Add IMDb metadata fields (votes, metascore, box office, awards) | 5b2d30877920 |
| a1b2c3d4e5f6 | Add audit_log and slug_redirects | 0e20a4767de8 |
| b7c8d9e0f1a2 | Add view tracking table | a1b2c3d4e5f6 |
| c3d4e5f6a7b8 | Widen box_office column to 300 chars | b7c8d9e0f1a2 |
| d4e5f6a7b8c9 | Add email_verified_at, points columns to users | c3d4e5f6a7b8 |
| e5f6a7b8c9d0 | Add email_outbox, password_reset_tokens, email_verification_tokens | d4e5f6a7b8c9 |
| f6a7b8c9d0e1 | Add community tables (points_ledger, invitations, registration_applications, contributions) | e5f6a7b8c9d0 |
| 9b777277189c | Add vault_links, can_auto_approve to users | f6a7b8c9d0e1 |
| a7b8c9d0e1f3 | Add site_settings table | 9b777277189c |
| b8c9d0e1f2a4 | Add reward_amount to invitations | a7b8c9d0e1f3 |
| c9d0e1f2a3b4 | Add note to points_ledger and drop users.points_lifetime | b8c9d0e1f2a4 |
| d0e1f2a3b4c5 | Add moderation_note and is_hidden to reviews and comments | c9d0e1f2a3b4 |
| 036cc075c39f | Add avatar fields to users | d0e1f2a3b4c5 |
| f80dcd6777d3 | Add social system tables (friends, messaging, notifications) | 036cc075c39f |
| f81e9a2b6c4d5 | Add user_reports table | f80dcd6777d3 |
| e2d4c8f7a1b3e5d9 | Add message_reactions, message_events, reply/edit/delete-for-everyone columns | f81e9a2b6c4d5 |

**Current applied head:** `e2d4c8f7a1b3e5d9` (applied 2026-12-15).

---

## Conventions

- **IDs**: 32-char hex UUIDs (lowercase, no hyphens) via `uuid.uuid4().hex`
- **Timestamps**: naive UTC in DB; `local_dt` Jinja filter converts to display timezone
- **Emails**: lowercased on insert
- **Slugs**: `slugify()` service (ASCII-only, hyphen-separated)
- **Enums**: stored as strings, validated in models via `Literal` type hints
- **Soft deletes**: not used; FKs CASCADE or SET NULL as appropriate
- **Indexes**: created for every FK, unique constraint, and common query filter

---

## Schema Evolution Rules

1. **Additive changes**: new tables, columns (nullable or with default), indexes → safe, no data migration
2. **Renames**: use Alembic `op.rename_column()` / `op.rename_table()` with `postgresql_using` for type changes
3. **Destructive changes**: dropping columns/tables → verify no code references remain, then backfill `op.drop_column()` with batch mode on SQLite
4. **Data migrations**: write `upgrade()` logic that runs UPDATE statements, verify on a snapshot before prod
5. **Rollback safety**: every migration must have a working `downgrade()` that restores the prior schema (data loss acceptable on down only)
