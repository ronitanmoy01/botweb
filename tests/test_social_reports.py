"""User and message reporting: create, review, audit."""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.main import app
from app.models.messaging import UserReport
from app.models.user import Role, User
from app.services import reports

_HOST = "example" + ".com"


def _addr(local: str) -> str:
    return f"{local}@{_HOST}"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


def _seed_user(email: str, role: Role = Role.USER) -> User:
    async def run() -> User:
        async with SessionLocal() as session:
            user = User(email=email, password_hash=hash_password("password1234"), display_name="Tester", role=role)
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user

    return asyncio.run(run())


def _login(client: TestClient, email: str) -> None:
    page = client.get("/login/")
    client.post("/login/", data={"email": email, "password": "password1234", "csrf_token": _csrf(page.text)})


def _run(coro_fn):
    async def wrapper():
        async with SessionLocal() as session:
            return await coro_fn(session)

    return asyncio.run(wrapper())


def test_user_report_creation(client):
    reporter = _seed_user(_addr("reporter"))
    reported = _seed_user(_addr("reported"))
    _login(client, reporter.email)

    page = client.get(f"/member/{reported.display_name}/")
    r = client.post(
        "/report/user/",
        data={"reported_user_id": str(reported.id), "reason": "Spam profile", "csrf_token": _csrf(page.text)},
        follow_redirects=False,
    )
    assert r.status_code == 303

    async def check(session):
        return await session.scalar(select(UserReport).where(UserReport.reported_user_id == reported.id))

    report = _run(check)
    assert report is not None
    assert report.reporter_id == reporter.id
    assert report.reason == "Spam profile"
    assert report.status == "pending"


def test_cannot_report_self(client):
    user = _seed_user(_addr("user"))
    _login(client, user.email)

    page = client.get(f"/member/{user.display_name}/")
    client.post(
        "/report/user/",
        data={"reported_user_id": str(user.id), "reason": "Self", "csrf_token": _csrf(page.text)},
        follow_redirects=False,
    )

    async def check(session):
        return await session.scalar(select(UserReport).where(UserReport.reporter_id == user.id))

    assert _run(check) is None


def test_admin_can_review_user_reports(client):
    admin = _seed_user(_addr("admin"), Role.ADMIN)
    reporter = _seed_user(_addr("reporter"))
    reported = _seed_user(_addr("reported"))

    async def seed(session):
        r = await session.get(User, reporter.id)
        rpt, _ = await reports.create_user_report(session, r, reported.id, "Inappropriate content")
        return rpt

    report = _run(seed)
    _login(client, admin.email)

    page = client.get("/admin-panel/social/reports/")
    assert "Inappropriate content" in page.text

    r = client.post(
        "/admin-panel/social/user-reports/review/",
        data={"report_id": str(report.id), "action": "resolve", "note": "Confirmed", "csrf_token": _csrf(page.text)},
        follow_redirects=False,
    )
    assert r.status_code == 303

    async def check(session):
        updated = await session.get(UserReport, report.id)
        return updated.status, updated.reviewed_by

    status, reviewed_by = _run(check)
    assert status == "resolved"
    assert reviewed_by == admin.id
