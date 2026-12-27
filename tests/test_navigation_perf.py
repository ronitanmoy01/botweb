"""Regression tests for the batched navigation paths.

The member directory, inbox and friend lists used to run one query per row
(~102 queries on /members/ with 24 members). These pin the batched results so a
later refactor cannot quietly reintroduce the N+1 or change what is rendered.
"""

import asyncio
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, update

from app.core.database import SessionLocal, engine
from app.core.security import hash_password
from app.main import app
from app.models.friends import Friendship, UserBlock, UserPresence, pair_key
from app.models.messaging import Message
from app.models.user import Role, User
from app.services import messaging, presence, social_permissions


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _seed(*specs: tuple[str, str]) -> list[User]:
    async def run() -> list[User]:
        async with SessionLocal() as session:
            users = [
                User(email=email, password_hash=hash_password("password1234"), display_name=name, role=Role.USER)
                for email, name in specs
            ]
            session.add_all(users)
            await session.commit()
            return users

    return asyncio.run(run())


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


def _login(client: TestClient, email: str) -> None:
    page = client.get("/login/")
    r = client.post("/login/", data={"email": email, "password": "password1234", "csrf_token": _csrf(page.text)})
    assert r.status_code in (200, 303)


def test_batched_permission_and_presence_helpers_match_single_row_calls():
    viewer, friend, stranger, blocker = _seed(
        ("v@example.com", "viewer"), ("f@example.com", "friend"), ("s@example.com", "stranger"), ("b@example.com", "blocker")
    )

    async def run():
        async with SessionLocal() as session:
            low, high = pair_key(viewer.id, friend.id)
            session.add(Friendship(user_a_id=uuid.UUID(low), user_b_id=uuid.UUID(high)))
            session.add(UserBlock(blocker_id=blocker.id, blocked_id=viewer.id))
            # last_seen_at is what "online" means; is_online alone is not enough.
            session.add(UserPresence(user_id=friend.id, is_online=True, last_seen_at=datetime.now(timezone.utc).replace(tzinfo=None)))
            await session.commit()
            ids = [friend.id, stranger.id, blocker.id]
            blocked = await social_permissions.blocked_ids(session, viewer.id, ids)
            friends = await social_permissions.friendship_ids(session, viewer.id, ids)
            online = await presence.is_online_live_many(session, ids)
            singles = {
                "blocked": {i for i in ids if await social_permissions.is_blocked(session, viewer.id, i)},
                "friends": {i for i in ids if await social_permissions.are_friends(session, viewer.id, i)},
                "online": {i for i in ids if await presence.is_online_live(session, i)},
            }
            return blocked, friends, online, singles

    blocked, friends, online, singles = asyncio.run(run())
    # Blocking is mutual in effect, so the blocker is reported either way.
    assert blocked == singles["blocked"] == {blocker.id}
    assert friends == singles["friends"] == {friend.id}
    assert {i for i, is_on in online.items() if is_on} == singles["online"] == {friend.id}


def test_inbox_batches_match_per_conversation_unread():
    me, alice, bob = _seed(("me@example.com", "me"), ("a@example.com", "alice"), ("b@example.com", "bob"))

    async def run():
        async with SessionLocal() as session:
            conv_a, _ = await messaging.get_or_create_conversation(session, me.id, alice.id)
            conv_b, _ = await messaging.get_or_create_conversation(session, me.id, bob.id)
            for i in range(3):
                await messaging.send_message(session, alice, conv_a.id, f"a{i}")
            await messaging.send_message(session, bob, conv_b.id, "b0")
            await messaging.send_message(session, me, conv_b.id, "mine")
            # SQLite's server-side now() is second-precision, so back-date the seeded
            # messages to make "newest" unambiguous for the assertions below.
            base = datetime(2026, 1, 1, tzinfo=timezone.utc).replace(tzinfo=None)
            for i, content in enumerate(["a0", "a1", "a2", "b0", "mine"]):
                await session.execute(
                    update(Message).where(Message.content == content).values(created_at=base + timedelta(minutes=i))
                )
            await session.commit()
            rows = await messaging.inbox(session, me.id)
            expected = {
                conv_a.id: await messaging.conversation_unread(session, conv_a.id, me.id),
                conv_b.id: await messaging.conversation_unread(session, conv_b.id, me.id),
            }
            return rows, expected

    rows, expected = asyncio.run(run())
    got = {row["conversation"].id: row["unread"] for row in rows}
    assert got == expected
    assert sorted(got.values()) == [1, 3]
    # The newest visible message is shown, own messages included.
    by_name = {row["member"].display_name: row for row in rows}
    assert by_name["alice"]["last_message"].content == "a2"
    assert by_name["bob"]["last_message"].content == "mine"


def test_members_directory_hides_blocked_and_respects_privacy(client):
    viewer, friend, closed, blocked = _seed(
        ("v2@example.com", "viewer2"), ("f2@example.com", "friend2"), ("c2@example.com", "closed2"), ("b2@example.com", "blocked2")
    )

    async def run():
        async with SessionLocal() as session:
            low, high = pair_key(viewer.id, friend.id)
            session.add(Friendship(user_a_id=uuid.UUID(low), user_b_id=uuid.UUID(high)))
            session.add(UserBlock(blocker_id=viewer.id, blocked_id=blocked.id))
            target = await session.get(User, closed.id)
            target.message_privacy = "friends_only"
            await session.commit()

    asyncio.run(run())
    _login(client, viewer.email)
    body = client.get("/members/").text

    assert "blocked2" not in body  # blocked members never render
    assert f"/messages/{friend.id}/" in body  # friends can always be messaged
    assert f"/messages/{closed.id}/" not in body  # friends-only stranger gets no Message button
    assert "viewer2" in body  # the viewer still sees their own card


def test_api_requests_skip_header_badge_counts(client):
    """The typing poll fires every 2s per open chat; badge aggregates must not ride on it."""
    me, other = _seed(("m2@example.com", "me2"), ("o2@example.com", "o2"))

    async def run():
        async with SessionLocal() as session:
            conv, _ = await messaging.get_or_create_conversation(session, me.id, other.id)
            await messaging.send_message(session, other, conv.id, "unread for me")
            return conv.id

    conversation_id = asyncio.run(run())
    _login(client, me.email)
    token = re.search(r'name="csrf-token" content="([^"]+)"', client.get("/").text).group(1)

    statements: list[str] = []

    def _record(conn, cursor, statement, params, context, executemany):
        statements.append(statement.lower())

    event.listen(engine.sync_engine, "before_cursor_execute", _record)
    try:
        r = client.post(
            "/api/messages/typing",
            json={"conversation_id": str(conversation_id), "csrf_token": token, "typing": True},
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _record)

    assert r.status_code == 200
    assert not any("count(" in s for s in statements), statements
