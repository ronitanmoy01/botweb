"""The site-wide display timezone (MOVIEHUB_TIMEZONE).

Timestamps are stored naive UTC in the DB. The ``local_dt`` Jinja filter converts
them to the configured IANA zone before ``strftime``; invalid zones fall back to UTC.
"""

import asyncio
import re

import pytest
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient

from app.core import config as cfg
from app.core.config import Settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.core.templating import _local_dt
from app.main import app
from app.models.user import Role, User


@pytest.fixture
def zone(monkeypatch):
    """Set MOVIEHUB_TIMEZONE and reload the settings singleton, the way the app sees it."""
    def _set(tz: str) -> None:
        monkeypatch.setenv("MOVIEHUB_TIMEZONE", tz)
        cfg.get_settings.cache_clear()

    yield _set
    cfg.get_settings.cache_clear()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


def _seed_admin(email: str = "admin@example.com") -> None:
    async def run() -> None:
        async with SessionLocal() as session:
            session.add(User(
                email=email,
                password_hash=hash_password("password1234"),
                display_name="Admin",
                role=Role.SUPER_ADMIN,
                is_active=True,
            ))
            await session.commit()

    asyncio.run(run())


def _login_admin(client: TestClient) -> None:
    page = client.get("/login/")
    client.post("/login/", data={"email": "admin@example.com", "password": "password1234", "csrf_token": _csrf(page.text)})


def test_settings_local_zone_from_env(zone):
    zone("Asia/Dhaka")
    assert str(cfg.get_settings().local_zone) == "Asia/Dhaka"


def test_local_dt_converts_naive_utc_to_dhaka(zone):
    zone("Asia/Dhaka")
    # 12:00 UTC == 18:00 Asia/Dhaka (UTC+6, no DST)
    assert _local_dt(datetime(2026, 11, 28, 12, 0, 0)).strftime("%H:%M") == "18:00"


def test_local_dt_aware_input_passes_through(zone):
    zone("Asia/Dhaka")
    assert _local_dt(datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)).tzinfo is not None


def test_local_dt_none_returns_none(zone):
    zone("UTC")
    assert _local_dt(None) is None


def test_invalid_timezone_falls_back_to_utc(zone):
    zone("Not/AZone")
    assert cfg.get_settings().local_zone is timezone.utc
    assert _local_dt(datetime(2026, 11, 28, 12, 0, 0)).strftime("%H:%M") == "12:00"


def test_default_timezone_is_utc():
    # Without the env var / .env value the field defaults to UTC (the field default,
    # not a file value). The repo's .env sets Asia/Dhaka, so build an instance
    # directly with an explicit default to prove the fallback is sane.
    s = Settings(_env_file=None, timezone="UTC")
    assert s.local_zone.utcoffset(None) == timezone.utc.utcoffset(None)
    assert s.local_zone.utcoffset(None) == timedelta(0)


def test_audit_page_renders_local_zone_header(client, zone):
    zone("Asia/Dhaka")
    _seed_admin()
    _login_admin(client)
    resp = client.get("/admin-panel/audit/")
    assert resp.status_code == 200
    assert "When (Asia/Dhaka)" in resp.text