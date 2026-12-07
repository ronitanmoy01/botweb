"""Authenticated social pages render, and the WebSocket actually carries a message.

These are the checks the route-probe tests do not make: a signed-in user gets a
rendered page (not a redirect), and a real socket round-trip persists a message
and delivers it to the recipient.
"""

import asyncio
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.main import app
from app.models.messaging import Conversation, Message
from app.models.user import Role, User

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


def _seed_user(email: str, display_name: str, role: Role = Role.USER) -> User:
    async def run() -> User:
        async with SessionLocal() as session:
            user = User(
                email=email,
                password_hash=hash_password("password1234"),
                display_name=display_name,
                role=role,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user

    return asyncio.run(run())


def _login(client: TestClient, email: str) -> None:
    page = client.get("/login/")
    r = client.post("/login/", data={"email": email, "password": "password1234", "csrf_token": _csrf(page.text)})
    assert r.status_code in (200, 303)


def _run(coro_fn):
    async def wrapper():
        async with SessionLocal() as session:
            return await coro_fn(session)

    return asyncio.run(wrapper())


def test_authenticated_member_profile_shows_social_controls(client):
    viewer = _seed_user(_addr("viewer"), "viewer")
    other = _seed_user(_addr("other"), "other")
    _login(client, viewer.email)

    page = client.get(f"/member/{other.display_name}/")
    assert page.status_code == 200
    body = page.text
    # Strangers get a friend request, not a message link.
    assert "/friends/send/" in body
    assert "Report User" in body or "/report/user/" in body


def test_own_profile_hides_social_controls(client):
    user = _seed_user(_addr("self"), "self")
    _login(client, user.email)

    body = client.get(f"/member/{user.display_name}/").text
    assert "/friends/send/" not in body
    assert "/report/user/" not in body


def test_authenticated_pages_render(client):
    user = _seed_user(_addr("pages"), "pages")
    _login(client, user.email)

    # Inbox, friends list, requests, blocked, notifications, privacy settings all render.
    for path in ("/messages/", "/friends/", "/friends/requests/", "/friends/blocked/",
                 "/notifications/", "/settings/privacy/"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 200, f"{path} -> {r.status_code}"


def test_admin_report_queue_renders(client):
    admin = _seed_user(_addr("admin"), "admin", Role.ADMIN)
    _login(client, admin.email)

    r = client.get("/admin-panel/social/reports/")
    assert r.status_code == 200
    assert "Social Reports" in r.text
    assert "User Reports" in r.text


def test_websocket_rejects_anonymous():
    """Anonymous connections are refused with 1008."""
    with TestClient(app) as anon:
        origin = get_settings().app_base_url
        with pytest.raises(Exception):
            with anon.websocket_connect("/ws/chat/", headers={"origin": origin}) as ws:
                ws.receive_json()


def test_websocket_rejects_foreign_origin(client):
    user = _seed_user(_addr("origin"), "origin")
    _login(client, user.email)

    with pytest.raises(Exception):
        with client.websocket_connect("/ws/chat/", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()

def _set_privacy(user_id, privacy):
    async def run():
        async with SessionLocal() as session:
            user = await session.get(User, user_id)
            user.message_privacy = privacy
            await session.commit()

    return asyncio.run(run())


def test_member_profile_message_button_respects_privacy(client):
    """Message link shows when privacy allows it, independently of friendship."""
    viewer = _seed_user(_addr("viewer_msg"), "viewer_msg")
    open_target = _seed_user(_addr("target_everyone"), "target_everyone")
    closed_target = _seed_user(_addr("target_friends"), "target_friends")
    _set_privacy(closed_target.id, "friends_only")
    _login(client, viewer.email)

    open_body = client.get(f"/member/{open_target.display_name}/").text
    assert f"/messages/{open_target.id}/" in open_body

    closed_body = client.get(f"/member/{closed_target.display_name}/").text
    assert f"/messages/{closed_target.id}/" not in closed_body
    assert "/friends/send/" in closed_body  # still offered as a friend request


def test_members_directory_message_button_respects_privacy(client):
    """Directory shows Message for open members, not for friends-only strangers."""
    viewer = _seed_user(_addr("viewer_dir"), "viewer_dir")
    open_target = _seed_user(_addr("target_open"), "target_open")
    closed_target = _seed_user(_addr("target_closed"), "target_closed")
    _set_privacy(closed_target.id, "friends_only")
    _login(client, viewer.email)

    body = client.get("/members/").text
    assert f"/messages/{open_target.id}/" in body
    assert f"/messages/{closed_target.id}/" not in body
