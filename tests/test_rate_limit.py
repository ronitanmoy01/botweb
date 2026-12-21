"""Rate limiting: below/above the limit, 429 shape, Retry-After, key identity.

The rest of the suite runs with ``MOVIEHUB_RATE_LIMIT_ENABLED=false`` (see
conftest). Each test here turns the limiter back on for its own duration and
resets its storage, so per-IP buckets from one test never leak into the next.
"""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.ratelimit import auth_only, limiter, per_ip
from app.core.security import hash_password
from app.main import app
from app.models.user import Role, User

_OTHER_IP = "203.0.113.9"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def admin_user():
    return _seed_user("rl-admin@example.com", "Admin", Role.SUPER_ADMIN)


@pytest.fixture
def limits_on():
    """Enable the limiter and clear storage around one test."""
    limiter.enabled = True
    limiter.reset()
    yield limiter
    limiter.enabled = False
    limiter.reset()


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


def _seed_user(email: str, name: str = "Tester", role: Role = Role.USER) -> User:
    async def run() -> User:
        async with SessionLocal() as session:
            user = User(email=email, password_hash=hash_password("password1234"), display_name=name, role=role)
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user

    return asyncio.run(run())


def _login(client: TestClient, email: str) -> None:
    page = client.get("/login/")
    client.post("/login/", data={"email": email, "password": "password1234", "csrf_token": _csrf(page.text)})


def _post_login(client: TestClient, email: str = "nobody@example.com") -> int:
    page = client.get("/login/")
    return client.post(
        "/login/", data={"email": email, "password": "wrongpass1234", "csrf_token": _csrf(page.text)}
    ).status_code


def test_requests_under_the_limit_succeed(client, limits_on):
    """Login allows 5 per minute per IP; the first four are served normally."""
    codes = [_post_login(client, f"rl-under-{i}@example.com") for i in range(4)]
    assert all(code != 429 for code in codes), codes


def test_exceeding_the_limit_returns_429(client, limits_on):
    # Distinct emails so the per-email login lockout is not what fires the 429.
    codes = [_post_login(client, f"rl-over-{i}@example.com") for i in range(6)]
    assert all(code != 429 for code in codes[:5]), codes
    assert codes[5] == 429


def test_login_is_limited_per_account_across_ips(client, limits_on):
    """The account bucket is keyed on the submitted email, not only the IP."""
    user = _seed_user("rl-acct@example.com", "Acct")
    other = TestClient(app, client=(_OTHER_IP, 12345))
    try:
        codes = [_post_login(client, user.email) for _ in range(3)]
        codes += [_post_login(other, user.email) for _ in range(3)]
        assert all(code != 429 for code in codes[:5]), codes
        assert codes[5] == 429  # sixth attempt for this account, third IP untouched
    finally:
        other.close()


def test_account_key_is_empty_without_a_form():
    from app.core import ratelimit

    class _Req:
        client = type("C", (), {"host": "198.51.100.7"})()
        headers = {}
        session = {}
        _form = None

    assert ratelimit.account(_Req()) == ""
    assert ratelimit.no_account(_Req()) is True


def test_account_key_uses_the_submitted_email():
    from app.core import ratelimit

    class _Form:
        def get(self, key, default=""):
            return "  Mixed@Example.COM " if key == "email" else default

    class _Req:
        client = type("C", (), {"host": "198.51.100.7"})()
        headers = {}
        session = {}
        _form = _Form()

    assert ratelimit.account(_Req()) == "account:mixed@example.com"
    assert ratelimit.no_account(_Req()) is False


def test_signed_in_key_is_empty_when_anonymous():
    from app.core import ratelimit

    class _Req:
        client = type("C", (), {"host": "198.51.100.7"})()
        headers = {}
        session = {}

    assert ratelimit.signed_in(_Req()) == ""
    assert ratelimit.anonymous(_Req()) is True


def test_anonymous_traffic_is_not_double_counted_by_stacked_limits(client, limits_on):
    """Anonymous search is capped once per IP (60/min), not 60/min IP + 60/min IP."""
    for _ in range(60):
        assert client.get("/search/?q=x").status_code != 429
    assert client.get("/search/?q=x").status_code == 429



def test_429_message_comes_from_the_endpoint_policy(client, limits_on):
    """A route with an error_message shows it instead of the generic sentence."""
    for i in range(6):
        _post_login(client, f"rl-msg-{i}@example.com")
    response = client.post("/login/", data={"email": "rl-msg-last@example.com"})
    assert response.status_code == 429
    assert "Too many sign-in attempts" in response.json()["error"]


def test_429_is_friendly_json_with_retry_after(client, limits_on):
    for _ in range(60):
        client.get("/search/?q=x")  # 60/minute per user-or-IP
    response = client.get("/search/?q=x")
    assert response.status_code == 429
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert isinstance(body.get("error"), str)
    assert body["error"]  # a human message, never a stack trace
    assert "Traceback" not in body["error"]
    assert response.headers["Retry-After"].isdigit()
    assert int(response.headers["Retry-After"]) >= 0
    # The standard slowapi headers ride along too.
    assert response.headers["X-RateLimit-Limit"] == "60"


def test_limits_are_independent_per_client_ip(client, limits_on):
    """A different socket peer is a different bucket, so it is not throttled."""
    for i in range(6):
        _post_login(client, f"rl-ip-{i}@example.com")
    assert _post_login(client, "rl-ip-last@example.com") == 429

    other = TestClient(app, client=(_OTHER_IP, 12345))
    try:
        assert _post_login(other, "rl-other-ip@example.com") != 429
    finally:
        other.close()


def test_authenticated_users_get_their_own_budget(client, limits_on):
    """Per-user keys mean two signed-in members do not share one bucket."""
    first = _seed_user("rl-first@example.com", "First")
    second = _seed_user("rl-second@example.com", "Second")

    _login(client, first.email)
    token = _csrf(client.get("/profile/").text)
    for _ in range(30):
        client.post("/api/favorite/add/", data={"movie_id": "", "csrf_token": token})  # 30/minute per user
    blocked = client.post("/api/favorite/add/", data={"csrf_token": token})
    assert blocked.status_code == 429

    other = TestClient(app)
    try:
        _login(other, second.email)
        token2 = _csrf(other.get("/profile/").text)
        allowed = other.post("/api/favorite/add/", data={"csrf_token": token2})
        assert allowed.status_code != 429
    finally:
        other.close()


def test_anonymous_and_authenticated_keys_differ():
    """The key helpers separate a member from anonymous traffic on one IP."""

    class _FakeRequest:
        client = type("C", (), {"host": "198.51.100.7"})()
        headers = {}
        session = {"user_id": "abc123"}

    class _AnonRequest:
        client = type("C", (), {"host": "198.51.100.7"})()
        headers = {}
        session = {}

    assert per_ip(_FakeRequest()) == per_ip(_AnonRequest()) == "ip:198.51.100.7"
    assert auth_only(_FakeRequest()) == "user:abc123"
    assert auth_only(_AnonRequest()) == "user:anonymous"


def test_forwarded_headers_are_ignored_from_untrusted_peers(monkeypatch):
    """A client cannot spoof X-Forwarded-For unless it is a configured proxy."""
    from app.core import ratelimit

    settings = get_settings()
    monkeypatch.setattr(settings, "rate_limit_trusted_proxies", "", raising=False)

    class _Req:
        client = type("C", (), {"host": "198.51.100.7"})()
        headers = {"x-forwarded-for": "1.2.3.4", "x-real-ip": "1.2.3.4"}
        session = {}

    assert ratelimit.client_ip(_Req()) == "198.51.100.7"


def test_forwarded_headers_are_honored_from_trusted_proxies(monkeypatch):
    from app.core import ratelimit

    settings = get_settings()
    monkeypatch.setattr(settings, "rate_limit_trusted_proxies", "10.0.0.5", raising=False)

    class _Req:
        client = type("C", (), {"host": "10.0.0.5"})()
        headers = {"x-forwarded-for": "1.2.3.4, 10.0.0.5"}
        session = {}

    assert ratelimit.client_ip(_Req()) == "1.2.3.4"


def test_missing_client_address_does_not_crash():
    from app.core import ratelimit

    class _Req:
        client = None
        headers = {}
        session = {}

    assert ratelimit.client_ip(_Req()) == "unknown"
    assert ratelimit.per_ip(_Req()) == "ip:unknown"


def test_disabled_limiter_lets_every_request_through(client):
    limiter.enabled = False
    limiter.reset()
    try:
        codes = [_post_login(client, f"rl-off-{i}@example.com") for i in range(8)]
        assert all(code != 429 for code in codes), codes
    finally:
        limiter.reset()


def test_existing_auth_still_works_with_limits_on(client, limits_on):
    user = _seed_user("rl-auth@example.com", "Authy")
    _login(client, user.email)
    assert client.get("/profile/").status_code == 200


def test_sse_stream_is_exempt_from_rate_limiting(client, limits_on):
    """The long-lived event stream is never counted, so heartbeats cannot 429 it."""
    user = _seed_user("rl-sse@example.com", "Sse")
    _login(client, user.email)
    with client.stream("GET", "/api/events/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")


def test_health_check_is_exempt_from_rate_limiting(client, limits_on):
    """The uptime probe must never be throttled, or a load balancer sees 503."""
    for _ in range(130):
        assert client.get("/healthz").status_code == 200


def test_default_limit_applies_to_browser_html_requests(client, limits_on):
    """The general default still counts requests that ask for HTML."""
    headers = {"Accept": "text/html,application/xhtml+xml"}
    for _ in range(120):
        assert client.get("/help/", headers=headers).status_code == 200
    response = client.get("/help/", headers=headers)
    assert response.status_code == 429
    assert response.headers["X-RateLimit-Limit"] == "120"
    assert "Traceback" not in response.text


def test_browser_gets_html_429_page(client, limits_on):
    """A form page requested by a browser gets the rendered 429, not raw JSON."""
    headers = {"Accept": "text/html,application/xhtml+xml"}
    for _ in range(60):
        client.get("/search/?q=x", headers=headers)
    response = client.get("/search/?q=x", headers=headers)
    assert response.status_code == 429
    assert response.headers["content-type"].startswith("text/html")
    assert "429" in response.text
    assert "Traceback" not in response.text
    assert response.headers["Retry-After"].isdigit()


def test_general_default_limit_covers_undecorated_routes(client, limits_on):
    """Routes without their own decorator fall under RATE_LIMIT_DEFAULT (120/min)."""
    for _ in range(120):
        assert client.get("/help/").status_code != 429
    response = client.get("/help/")
    assert response.status_code == 429
    assert response.headers["X-RateLimit-Limit"] == "120"


def test_static_assets_are_not_rate_limited(client, limits_on):
    for _ in range(130):
        response = client.get("/static/css/app.css")
        assert response.status_code == 200


def test_trusted_proxy_with_blank_forwarded_header_falls_back_to_peer(monkeypatch):
    from app.core import ratelimit

    settings = get_settings()
    monkeypatch.setattr(settings, "rate_limit_trusted_proxies", "10.0.0.5", raising=False)

    class _Req:
        client = type("C", (), {"host": "10.0.0.5"})()
        headers = {"x-forwarded-for": "", "x-real-ip": ""}
        session = {}

    assert ratelimit.client_ip(_Req()) == "10.0.0.5"


# -- admin-editable limits -----------------------------------------------------


def test_admin_settings_page_lists_every_policy(client, admin_user):
    from app.core import ratelimit

    _login(client, admin_user.email)
    page = client.get("/admin-panel/settings/")
    assert page.status_code == 200
    for _heading, entries in ratelimit.POLICY_GROUPS:
        for scope, _label in entries:
            assert f'name="rl_{scope}"' in page.text, scope
    assert 'name="rate_limit_default"' in page.text


def test_admin_can_change_a_limit_live(client, admin_user, limits_on):
    from app.core import ratelimit

    _login(client, admin_user.email)
    token = _csrf(client.get("/admin-panel/settings/").text)
    # Sign-in allows 5/minute per IP; raise it to 8/minute.
    response = client.post(
        "/admin-panel/settings/save/",
        data={"rl_login": "8/minute", "rate_limit_default": "120/minute", "csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 303

    async def stored() -> str | None:
        from sqlalchemy import select

        from app.core.database import SessionLocal
        from app.models.site_settings import SiteSetting

        async with SessionLocal() as session:
            return await session.scalar(
                select(SiteSetting.value).where(SiteSetting.key == "rate_limit:login")
            )

    assert asyncio.run(stored()) == "8/minute"

    # The new budget is live in this process without a restart.
    limiter.reset()
    for i in range(8):
        assert _post_login(client, f"rl-panel-{i}@example.com") != 429
    assert _post_login(client, "rl-panel-last@example.com") == 429


def test_invalid_rate_limit_value_is_not_saved(client, admin_user, limits_on):
    from app.core import ratelimit

    _login(client, admin_user.email)
    token = _csrf(client.get("/admin-panel/settings/").text)
    before = ratelimit.policy_value("login")
    response = client.post(
        "/admin-panel/settings/save/",
        data={"rl_login": "not a limit", "csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert ratelimit.policy_value("login") == before
    page = client.get("/admin-panel/settings/")
    assert "Ignored invalid rate limit" in page.text


def test_stored_rate_limit_applies_on_startup(client, admin_user, limits_on):
    """A saved override hydrates the limiter, so a restart keeps the edited budget."""
    import asyncio

    from app.core import ratelimit
    from app.core.config import get_settings
    from app.core.database import SessionLocal
    from app.services import site_settings

    async def seed() -> None:
        async with SessionLocal() as session:
            await site_settings.set_value(session, "rate_limit:message_send", "7/minute")
            await site_settings.set_value(session, "rate_limit_default", "90/minute")
            await site_settings.apply_stored(session, get_settings())
            await session.commit()

    asyncio.run(seed())
    assert ratelimit.policy_value("message_send") == "7/minute"
    assert ratelimit.default_limit() == "90/minute"


def test_429_message_states_the_wait(client, limits_on):
    """Every 429 says how long to wait, replacing the vague 'Try again later.'"""
    for i in range(6):
        _post_login(client, f"rl-wait-{i}@example.com")
    response = client.post("/login/", data={"email": "rl-wait-last@example.com"})
    assert response.status_code == 429
    error = response.json()["error"]
    assert "Too many sign-in attempts." in error
    assert "later" not in error.lower()
    assert re.search(r"Try again in \d+ (second|minute|hour|day)s?\.", error), error
    assert "Retry-After" in response.headers


def test_wait_phrase_units():
    from app.core.ratelimit import _wait_phrase

    assert _wait_phrase(0) == "0 seconds"
    assert _wait_phrase(1) == "1 second"
    assert _wait_phrase(59) == "59 seconds"
    assert _wait_phrase(60) == "1 minute"
    assert _wait_phrase(121) == "3 minutes"
    assert _wait_phrase(3600) == "1 hour"
    assert _wait_phrase(7200) == "2 hours"
    assert _wait_phrase(86400) == "1 day"
    assert _wait_phrase(172800) == "2 days"

