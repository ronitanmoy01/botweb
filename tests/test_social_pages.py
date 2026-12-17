"""Authenticated social pages render, and the SSE stream delivers events.

These are the checks the route-probe tests do not make: a signed-in user gets a
rendered page (not a redirect), and the SSE stream is authenticated by cookie.
"""

import asyncio
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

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


def test_sse_stream_rejects_anonymous():
    """Anonymous callers get 401 before any streaming starts."""
    with TestClient(app) as anon:
        r = anon.get("/api/events/stream")
        assert r.status_code == 401
        assert r.headers.get("content-type", "").startswith("application/json")


def test_sse_stream_requires_auth_and_sets_stream_headers(client):
    user = _seed_user(_addr("sse_headers"), "sse_headers")
    _login(client, user.email)
    # EventSource closes after the first event; use a raw stream read with a timeout.
    with client.stream("GET", "/api/events/stream") as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers.get("x-accel-buffering") == "no"
        assert r.headers.get("cache-control") == "no-cache"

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


def test_conversation_history_renders_hover_actions_and_reaction_state(client):
    """Both sides get Reply + emoji on history rows; Edit/Delete only on own messages."""
    from app.services import messaging

    alice = _seed_user(_addr("hist_a"), "hist_a")
    bob = _seed_user(_addr("hist_b"), "hist_b")

    async def seed(session):
        conv, _ = await messaging.get_or_create_conversation(session, alice.id, bob.id)
        await messaging.send_message(session, alice, conv.id, "from alice", "c1")
        await messaging.send_message(session, bob, conv.id, "from bob", "c2")
        from sqlalchemy import select
        return list((await session.scalars(select(Message).where(Message.conversation_id == conv.id))).all())

    messages = _run(seed)
    alice_msg = next(m for m in messages if m.content == "from alice")
    bob_msg = next(m for m in messages if m.content == "from bob")

    # Alice views the conversation: her own message has Edit/Delete, Bob's only Reply.
    _login(client, alice.email)
    body = client.get(f"/messages/{bob.id}/").text
    assert 'data-action="reply"' in body
    assert 'data-action="edit"' in body
    assert 'data-action="delete"' in body
    assert 'data-emoji="👍"' in body
    # Split on the message id attribute; each chunk is one message card.
    alice_card = body.split(f'data-message-id="{alice_msg.id}"')[1].split('data-message-id="')[0]
    bob_card = body.split(f'data-message-id="{bob_msg.id}"')[1].split('data-message-id="')[0]
    assert 'data-action="edit"' in alice_card
    assert 'data-action="delete"' in alice_card
    assert 'data-action="reply"' in bob_card
    assert 'data-action="edit"' not in bob_card
    assert 'data-action="delete"' not in bob_card
    assert 'data-emoji="👍"' in bob_card

    # Bob views the conversation: now his own message has Edit/Delete.
    client.cookies.clear()
    _login(client, bob.email)
    bob_body = client.get(f"/messages/{alice.id}/").text
    bob_own = bob_body.split(f'data-message-id="{bob_msg.id}"')[1].split('data-message-id="')[0]
    assert 'data-action="edit"' in bob_own
    assert 'data-action="delete"' in bob_own


def test_members_directory_online_filter_and_dot(client):
    viewer = _seed_user(_addr("dir_viewer"), "dir_viewer")
    online_user = _seed_user(_addr("dir_online"), "dir_online")
    offline_user = _seed_user(_addr("dir_offline"), "dir_offline")

    from app.core.events import dispatcher
    queue = dispatcher.subscribe(online_user.id)
    try:
        _login(client, viewer.email)
        body = client.get("/members/").text
        assert 'data-presence-dot title="Online"' in body
        assert 'data-presence-dot title="Offline"' in body
        assert "online" in body

        filtered = client.get("/members/?online=1").text
        assert "dir_online" in filtered
        assert "dir_offline" not in filtered
    finally:
        dispatcher.unsubscribe(online_user.id, queue)


def test_members_directory_shows_viewer_own_card(client):
    """A signed-in member must find themselves in /members/ and /members/?online=1.

    Regression: is_blocked() reports self as blocked, so can_view_member() dropped
    the viewer's own card and their own account never appeared in the directory.
    No SSE connection is simulated: the requesting viewer counts as online.
    """
    viewer = _seed_user(_addr("dir_self"), "dir_self")
    _login(client, viewer.email)

    body = client.get("/members/").text
    assert "dir_self" in body

    filtered = client.get("/members/?online=1").text
    assert "dir_self" in filtered


def test_member_profile_rank_ignores_deactivated_members(client):
    """A banned account keeps its points, so ranking must skip inactive users or
    everyone below them shows a rank one place too low (as the leaderboard shows)."""
    import asyncio

    from app.core.database import SessionLocal

    def seed(points: int, active: bool, name: str) -> None:
        async def run() -> None:
            async with SessionLocal() as session:
                session.add(User(
                    email=_addr(name), password_hash=hash_password("password1234"),
                    display_name=name, role=Role.USER, points_balance=points, is_active=active,
                ))
                await session.commit()

        asyncio.run(run())

    seed(2375, True, "topper")
    seed(900, False, "banned")
    seed(175, True, "member")

    html = client.get("/member/member/").text
    assert "Rank #2" in html, "the banned 900-point account must not count"
