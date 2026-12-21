# MovieHub — Testing

**Last updated:** December 2026  
**Test count:** 301 passing  
**Coverage:** No gate configured (`pytest-cov` is not a project dependency)

## Test Strategy

MovieHub uses **integration-first testing**: hit real HTTP routes with FastAPI's `TestClient`, let them talk to a real (temporary) SQLite database. No mocking of internal code, only external services (IMDb scraper) are stubbed.

**Why:**
- Catches integration bugs (template rendering, session middleware, DB transactions)
- Fast enough (301 tests in ~108s)
- No test doubles needed for repos/services (the stack is thin)
- SQLite in a temp file, zero setup

## Test Structure

```
tests/
  conftest.py                    # Fixtures: temp DB, test client, seed helpers
  _probe_social_routes.py        # Manual probe (not collected): social GETs redirect anonymous to login
  test_foundation.py             # Health, homepage, 404, static files
  test_foundation_fixes.py       # Regression tests for foundation bugs
  test_auth.py                   # Login, register, logout, CSRF, settings save
  test_password_reset.py         # Forgot/reset password flow
  test_catalog.py                # Movie/series CRUD, filters
  test_search.py                 # Search functionality
  test_import_imdb_route.py      # IMDb import endpoint
  test_vault.py                  # Contribute flow, moderation, auto-approve (52 tests)
  test_points.py                 # Credit, charge, reserve, idempotency
  test_add_points.py             # Manual points script, over-reserved balance fix
  test_profile_dashboard.py      # Profile, sidebar active state
  test_admin_essentials.py       # Admin dashboard, role gates
  test_admin_dashboard_links.py  # Dashboard links
  test_admin_system_info.py      # System information page and build metadata
  test_uploads.py                # Image URL validation, admin vault/media editing
  test_avatar.py                 # Avatar URL validation and rendering
  test_timezone.py               # local_dt filter, email timestamps
  test_security_fixes.py         # CSRF, login lockout, password validation
  test_rate_limit.py             # slowapi: under/over limit, 429 shape, keys, proxy trust, exemptions, admin-editable limits (30 tests)
  test_header.py                 # Header rendering, navigation
  test_social_friends.py         # Send/accept/reject/cancel/remove, reciprocal, block
  test_social_messaging.py       # Conversation create, send, search, delete-for-me, privacy, idempotency
  test_social_reports.py         # User report create, self-report refusal, admin review
  test_social_pages.py           # Member profile controls, social pages render
  test_sse_events.py             # SSE stream: auth, replay, dedupe, typing/presence, receipts, reactions, edit/delete, CSRF, multi-tab (26 tests)
```

## Conftest Setup

**`tests/conftest.py`** runs before app import:

1. Points `MOVIEHUB_DATABASE_URL` at a temp SQLite file (`tempfile.NamedTemporaryFile`)
2. Sets `MOVIEHUB_ENVIRONMENT=test` (disables production secret check) and `MOVIEHUB_RATE_LIMIT_ENABLED=false` (rate limiting off by default; `test_rate_limit.py` turns it on)
3. Creates all tables via `Base.metadata.create_all()` (bypasses Alembic for speed)
4. `_isolate_state()` deletes every row before each test and calls `limiter.reset()` — **new models must be added to that delete list** (social models already there: `UserReport`, `MessageReport`, `Notification`, `MessageDeletion`, `Message`, `ConversationMember`, `Conversation`, `UserPresence`, `UserBlock`, `Friendship`, `FriendRequest`; SSE adds `MessageEvent` and `MessageReaction`)
5. Tests define their own `client` fixture per module (`with TestClient(app) as client:`); conftest does not share one
6. Seed/login/CSRF helpers (`_seed_user()`, `_seed_movie()`, `_login()`, `_csrf()`) are also defined locally in each test module
7. Cleans up temp DB after all tests

**Key pattern:**
```python
@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
```

**Seed helper:**
```python
def _seed_user(email: str, role: Role) -> User:
    async def run() -> User:
        async with SessionLocal() as session:
            user = User(
                email=email,
                password_hash=hash_password("password1234"),
                display_name="Tester",
                role=role,
                email_verified_at=datetime.now(timezone.utc) if verified else None,
            )
            session.add(user)
            await session.commit()
            return user
    return asyncio.run(run())
```

## Test Categories

### Foundation (test_foundation.py)
- `/healthz` returns 200 when DB up
- Homepage renders HTML with site name
- 404 page for missing routes
- Static files served
- Meta description present

### Authentication (test_auth.py, test_password_reset.py)
- Login: success, wrong password, nonexistent email, CSRF missing
- Register: invite-only mode, public mode, duplicate email, weak password
- Logout: clears session
- Email verification: token valid, expired, reused
- Password reset: forgot → token → reset → login with new password
- Login lockout: 5 failures → 15min lockout
- Settings: super_admin only, save persists to DB, change applies live

### Catalog (test_catalog.py, test_search.py, test_import_imdb_route.py)
- Create movie (admin), edit title, delete
- Slug change creates redirect
- Poster/backdrop stored as validated external HTTPS URLs
- Filter by genre/category/language
- Search by title
- IMDb import: scrape (mocked) → save metadata
- Series: create with seasons/episodes, nested forms

### Vault (test_vault.py)
- Contribute form: 2 links min, 0/1 rejected
- Member upload → draft title + pending links
- Admin approve → published + points credited once
- Auto-approve user → instant publish + approved links
- Suggest-link → pending
- Vault hidden with <2 approved links for anonymous users; signed-in users always see the suggestion form, even with 0 or 1 links
- IMDb-only titles show "No links to show yet" instead of an empty reveal button
- CSRF required on all POSTs

### Points (test_points.py)
- Credit: balance increases, ledger entry created
- Charge: balance decreases, fails if insufficient
- Reserve: held amount, balance decreases
- Release: reserved → available
- Idempotency: same key twice → only one entry
- Leaderboard: sorted by current `points_balance`, all roles visible

### Profile & Dashboard (test_profile_dashboard.py, test_admin_essentials.py)
- Profile page: favorites, watchlist, role badge, verification badge
- Edit display name: costs points (if configured), no-op rejected
- Sidebar active state: Dashboard not active on settings page
- Admin dashboard: stats cards, recent activity
- Role gates: user → 403 on admin routes

### Image URLs & Vault Links (test_uploads.py)
- `image_url()`: blank → None, rejects non-HTTPS/unsafe URLs, accepts HTTPS
- Admin movie form stores poster/backdrop URLs; invalid URL rejected; blank edit removes the image
- Admin vault links: add approved links, edit/remove, rendering

### Timezone (test_timezone.py)
- `local_dt` filter converts UTC → display timezone
- Email timestamp formatting
- Admin timezone change affects all dates

### Security (test_security_fixes.py)
- CSRF: missing token → 403, invalid token → 403
- Login lockout: 5 failures → 429 or 403
- Password length: min/max enforced
- SQL injection: parameterized queries (SQLAlchemy handles)
- XSS: user input escaped in templates (Jinja autoescape)

### Rate Limiting (test_rate_limit.py, 30 tests)
- **Budget:** requests under the limit succeed, the one past it returns `429`
- **429 shape:** friendly JSON body, `Retry-After` header, `X-RateLimit-Limit`; endpoint `error_message` is used when set; browser `Accept: text/html` gets the rendered `errors/429.html`
- **Identity:** per-account sign-in limit holds across different client IPs; key helpers return the expected `user:` / `ip:` / `account:` keys and empty keys without a form or session; anonymous traffic is not double-counted by stacked IP+user limits
- **Isolation:** separate client IPs and separate users each get their own budget; anonymous and authenticated keys differ
- **Proxies:** `X-Forwarded-For` / `X-Real-IP` are ignored from untrusted peers and honored from a configured trusted proxy; blank forwarded header falls back to the peer; a missing client address does not crash
- **Switch:** `limiter.enabled = False` lets every request through; `conftest.py` calls `limiter.reset()` **and** `reset_policies()` per test, so a limit edited by one test never leaks into the next
- **Exemptions:** `/api/events/stream` and `/healthz` are never limited; static files are not limited
- **Default limit:** an undecorated route (`/help/`) gets 120/min, then 429
- **Editable policies:** the settings page renders an input (`rl_<scope>`) for every registered policy and one `rate_limit_default`; saving a value stores `rate_limit:<scope>` and changes the live budget without a restart (sign-in raised to 8/min, 9th request → 429); an unparseable value is rejected with a flash message and the previous value kept; stored overrides hydrate the limiter through `apply_stored()` so a restart keeps them
- **429 wait text:** every limit message ends with the real wait ("Try again in 53 seconds.") instead of "Try again later."; `_wait_phrase` covers seconds/minutes/hours/days
- **No regressions:** existing auth still works with limits on

The suite sets `MOVIEHUB_RATE_LIMIT_ENABLED=false` in `conftest.py`; these tests turn the limiter on and call `limiter.reset()` before each test so windows are isolated.

### Social (test_social_*.py, _probe_social_routes.py)
- **Friends** (test_social_friends.py): send/accept/reject/cancel/remove, reciprocal accept (B already requested A → A's send creates friendship), self-request refusal, block side effects (removes friendship, cancels pending requests)
- **Messaging** (test_social_messaging.py): conversation creation and reuse (canonical pair), send persistence, blocked users, search, delete-for-me, `friends_only` privacy, `client_msg_id` idempotency
- **Reports** (test_social_reports.py): user report creation, self-report refusal, admin review (status + `reviewed_by`)
- **Pages** (test_social_pages.py): authenticated member profile shows friend/message controls, own profile hides them, authenticated social pages render (inbox, friends, notifications, privacy, admin queue), SSE stream rejects anonymous callers (401 JSON), SSE stream sets `text/event-stream` + `X-Accel-Buffering: no` + `Cache-Control: no-cache`, Message button respects privacy
- **SSE events** (test_sse_events.py, 26 tests): stream returns 401 for anonymous and after logout; no-buffering headers; delivery reaches recipient and ack goes to sender; events for different conversations stay separate; `Last-Event-ID` replay returns missed events in order with ascending ids; typing frames carry no `id:` and never enter the replay log; typing route rejects a blocked pair; a live connection counts as online; presence expires without connection/heartbeat; read receipt reaches sender; delivery receipt set when recipient connected and absent when offline; duplicate `dedupe_key` publishes once; retried send with same `client_msg_id` is one message; replay is scoped to the recipient; send denied by `nobody` privacy; bad CSRF → 403; unauthenticated send → 401/403; every open tab receives the event; heartbeat is `: ping\n\n`; `format_sse` with/without id; edit, delete-for-me/for-everyone, and reaction flows
- **Route probe** (_probe_social_routes.py): every social GET redirects anonymous to login, `/members/` is public

**Coverage gaps** (untested):
- Real browser UI (EventSource reconnect, browser notification permission, scroll-stick — no browser-driven tests)
- SSE streaming over a real long-lived HTTP connection (the stream generator is exercised directly against the dispatcher; header/auth checks use `TestClient.stream`)
- Multi-process delivery (single-process by design; `EventDispatcher` is the Redis seam)
- Migration execution against a real PostgreSQL database (tests build the schema with `create_all`; the migration chain runs via `alembic -c app/alembic.ini upgrade head` or Docker's CMD)

**Regression guards in place**:
- Naive-UTC datetime convention: every friend-request acceptance test would 500 on an aware `decided_at`
- `test_duplicate_send_is_idempotent` guards `client_msg_id` unique constraint
- `test_cannot_report_self` guards self-report refusal
- `test_blocked_users_cannot_open_conversation` guards block redirect
- `test_member_profile_message_button_respects_privacy` guards `can_message` permission checks
- `test_no_delivery_receipt_when_recipient_offline` / `test_delivery_receipt_set_when_recipient_connected` guard the SSE delivery-receipt path
- `test_typing_never_lands_in_replay_log` / `test_typing_frame_has_no_event_id` guard ephemeral-event non-persistence
- `test_forwarded_headers_are_ignored_from_untrusted_peers` guards per-IP limits against `X-Forwarded-For` spoofing
- `test_general_default_limit_covers_undecorated_routes` guards the default limit on routes under included routers (FastAPI 0.162 `_IncludedRouter` unwrapping)
- `test_anonymous_traffic_is_not_double_counted_by_stacked_limits` guards the `exempt_when` stacking behavior

## Running Tests

**Full suite:**
```bash
uv run pytest -q  # 301 tests, ~108s
```

**Social + SSE tests only:**
```bash
uv run pytest tests/test_social_*.py tests/test_sse_events.py tests/_probe_social_routes.py -q
```

**Single file:**
```bash
uv run pytest tests/test_auth.py -q
```

**Single test:**
```bash
uv run pytest tests/test_vault.py::test_contribute_requires_two_links -q
```

**Verbose:**
```bash
uv run pytest -v
```

**With coverage (requires adding pytest-cov first — it is not a project dependency):**
```bash
uv add --dev pytest-cov
uv run pytest --cov=app --cov-report=html
```

**Stop on first failure:**
```bash
uv run pytest -x
```

## Test Fixtures & Helpers

`tests/conftest.py` provides only the session database setup (`_create_tables`) and per-test isolation (`_isolate_state`). The rest are local conventions repeated in each test module:

| Helper | Purpose |
|---------|---------|
| `client` | TestClient with app, cleaned up after (defined per module) |
| `_seed_user(email, role, verified=True)` | Create a user |
| `_seed_movie(title, published=True)` | Create a movie |
| `_seed_series(title, published=True)` | Create a series |
| `_seed_invitation(inviter, invitee_email)` | Create an invite |
| `_seed_friendship(a, b)` | Create a friendship row |
| `_login(client, email, password)` | Log in (posts to /login/) |
| `_csrf(html)` / `_extract_csrf(html)` | Extract CSRF token from form HTML |

**Pattern:**
```python
def test_something(client):
    user = _seed_user("test@example.com", Role.USER)
    _login(client, "test@example.com", "password1234")
    response = client.get("/profile/")
    assert response.status_code == 200
```

## Common Patterns

### CSRF token extraction
```python
def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)

page = client.get("/login/")
token = _csrf(page.text)
client.post("/login/", data={"email": ..., "password": ..., "csrf_token": token})
```

### Seeding async data
```python
def _seed_movie(title: str, published: bool = True) -> Movie:
    async def run() -> Movie:
        async with SessionLocal() as session:
            movie = Movie(
                title=title,
                slug=slugify(title),
                status=MovieStatus.PUBLISHED if published else MovieStatus.DRAFT,
            )
            session.add(movie)
            await session.commit()
            return movie
    return asyncio.run(run())
```

### Testing admin-only routes
```python
def test_admin_requires_role(client):
    _seed_user("user@example.com", Role.USER)
    _login(client, "user@example.com", "password1234")
    response = client.get("/admin-panel/")
    assert response.status_code == 403
```

### Testing POST with redirect
```python
response = client.post(
    "/admin-panel/settings/save/",
    data={...},
    follow_redirects=False,  # assert 303, not final page
)
assert response.status_code == 303
```

### Testing points idempotency
```python
async def test_credit_idempotent():
    async with SessionLocal() as session:
        await points.credit(session, user, 100, PointsReason.CONTRIBUTION_APPROVED, "key-1")
        await points.credit(session, user, 100, PointsReason.CONTRIBUTION_APPROVED, "key-1")  # same key
        await session.commit()
        # balance should be +100, not +200
```

## Regression Tests

Every bug fix gets a test:

| Bug | Test | File |
|-----|------|------|
| Dashboard active on all pages | `test_sidebar_marks_only_the_current_page_active` | test_profile_dashboard.py |
| Contribute 500 (form undefined) | `test_member_upload_becomes_draft_with_pending_links` | test_vault.py |
| Invites 500 (settings undefined) | Covered by vault integration tests | test_vault.py |
| Deferred reward double-credit | `test_instant_publish_does_not_double_credit_on_retry` | test_vault.py |
| Settings not persisting | `test_site_settings_save_persists_and_applies` | test_auth.py |
| Settings change not applying live | `test_settings_save_applies_values_live` | test_auth.py |
| Friends acceptance naive datetime 500 | Covered by every acceptance test (would 500 if aware) | test_social_friends.py |
| Message button ignores privacy | `test_member_profile_message_button_respects_privacy` | test_social_pages.py |

## Debugging Failed Tests

**1. Single test fails:**
```bash
uv run pytest tests/test_auth.py::test_login_success -vv --tb=long
```

**2. Test hangs:**
- Check async fixture scope (should be function-scoped)
- Check `TestClient()` context manager (`with TestClient(app) as client:`)

**3. DB state pollution:**
- Each test gets fresh temp DB, but if test creates data and doesn't clean up, next test may see it
- Use unique emails per test (`uuid.uuid4().hex[:6]`)

**4. CSRF errors:**
- Every POST needs `csrf_token` from the form page
- `_csrf(page.text)` helper extracts it

**5. Session not persisting:**
- `TestClient` maintains cookies across requests, but `follow_redirects=False` may lose session
- Use `client.cookies` to inspect

## Coverage Report

No coverage gate is configured, and `pytest-cov` is not a project dependency. To measure locally:

```bash
uv pip install pytest-cov
uv run pytest --cov=app --cov-report=html
```

Areas with little or no automated coverage: the email worker's retry timing, IMDb scraper network paths, multi-process real-time delivery, and migration execution against PostgreSQL (tests use `create_all`).

## CI Integration

No CI workflow is configured in this repository yet. When adding one, this GitHub Actions workflow runs the suite:

```yaml
name: Tests
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v1
      - run: uv sync
      - run: uv run pytest -q
```

**Pre-commit hook (optional):**
```bash
#!/bin/sh
uv run pytest tests/ -q || exit 1
```

## Test Data Conventions

- **Emails:** `test@example.com`, `admin@example.com` (never `.test` — EmailStr rejects reserved TLDs)
- **Passwords:** `password1234` (14 chars, meets 12-char minimum)
- **Titles:** `Test Movie {uuid}`, `Test Series {uuid}` (unique per test)
- **Slugs:** `slugify(title)` (auto-generated)
- **Roles:** `Role.USER`, `Role.ADMIN`, `Role.SUPER_ADMIN`
- **Dates:** `datetime.now(timezone.utc)` (aware), stored as naive UTC in DB

## Testing Philosophy

1. **Integration over unit:** Test the route, not the helper
2. **Real DB:** SQLite temp file, no in-memory mocks
3. **No internal mocks:** Only external services (IMDb) stubbed
4. **Regression-proof:** Every bug fix gets a test
5. **Fast:** 301 tests in ~108s (acceptable for pre-commit)
6. **Readable:** Test names describe behavior (`test_member_upload_creates_draft_title_and_pending_links`)
7. **Idempotency matters:** Social services use idempotency keys; tests guard them (`test_duplicate_send_is_idempotent`)
8. **Datetime convention enforced:** Naive UTC in DB; tests would 500 on an aware value

## Anti-Patterns (Avoid)

- **Asserting on HTML structure:** Test behavior (`"Approved" in response.text`), not CSS classes
- **Hardcoded IDs:** Use returned object IDs, not `"1"`, `"2"`
- **Shared state:** Each test creates its own data
- **Sleeping:** Don't sleep for async (use `await`, or poll with timeout)
- **Testing implementation:** Test what the user sees, not internal function calls

## References

- pytest docs: https://docs.pytest.org/
- FastAPI testing: https://fastapi.tiangolo.com/tutorial/testing/
- httpx TestClient: https://www.python-httpx.org/
- `tests/conftest.py` (actual fixtures)
- `docs/ARCHITECTURE.md` (system overview)
