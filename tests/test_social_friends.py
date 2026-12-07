"""Friend requests, friendships, and blocking.

Defends the invariants: a reciprocal request creates exactly one friendship, a
block removes any friendship, and a blocked pair cannot exchange requests.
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
from app.models.friends import FriendRequest, FriendRequestStatus, Friendship, UserBlock, pair_key
from app.models.user import Role, User
from app.services import friends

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


def _login(client: TestClient, email: str, password: str = "password1234") -> None:
    page = client.get("/login/")
    client.post("/login/", data={"email": email, "password": password, "csrf_token": _csrf(page.text)})


def _run(coro_fn):
    async def wrapper():
        async with SessionLocal() as session:
            return await coro_fn(session)

    return asyncio.run(wrapper())


def test_send_friend_request(client):
    requester = _seed_user(_addr("requester"))
    recipient = _seed_user(_addr("recipient"))
    _login(client, requester.email)

    page = client.get("/members/")
    r = client.post(
        "/friends/send/", data={"recipient_id": str(recipient.id), "csrf_token": _csrf(page.text)}
    )
    assert r.status_code == 200 or r.status_code == 303

    async def check(session):
        return await session.scalar(
            select(FriendRequest).where(
                FriendRequest.requester_id == requester.id,
                FriendRequest.recipient_id == recipient.id,
                FriendRequest.status == FriendRequestStatus.PENDING,
            )
        )

    assert _run(check) is not None


def test_accept_friend_request_creates_friendship(client):
    requester = _seed_user(_addr("requester"))
    recipient = _seed_user(_addr("recipient"))

    async def seed(session):
        req = FriendRequest(requester_id=requester.id, recipient_id=recipient.id, status=FriendRequestStatus.PENDING)
        session.add(req)
        await session.commit()
        await session.refresh(req)
        return req

    request = _run(seed)

    _login(client, recipient.email)
    page = client.get("/friends/requests/")
    client.post("/friends/accept/", data={"request_id": str(request.id), "csrf_token": _csrf(page.text)})

    async def check(session):
        req = await session.get(FriendRequest, request.id)
        friendship = await session.scalar(select(Friendship))
        return req.status if req else None, friendship

    status, friendship = _run(check)
    assert status == FriendRequestStatus.ACCEPTED
    assert friendship is not None
    assert {friendship.user_a_id, friendship.user_b_id} == {requester.id, recipient.id}


def test_reciprocal_request_creates_friendship_immediately():
    user_a = _seed_user(_addr("a"))
    user_b = _seed_user(_addr("b"))

    async def seed(session):
        session.add(
            FriendRequest(requester_id=user_b.id, recipient_id=user_a.id, status=FriendRequestStatus.PENDING)
        )
        await session.commit()

    _run(seed)

    async def act(session):
        a = await session.get(User, user_a.id)
        b = await session.get(User, user_b.id)
        return await friends.send_request(session, a, b)

    ok, msg = _run(act)
    assert ok is True
    assert msg == "friendship_created"

    async def check(session):
        return await session.scalar(select(Friendship))

    assert _run(check) is not None


def test_block_user_and_removes_friendship(client):
    user_a = _seed_user(_addr("a"))
    user_b = _seed_user(_addr("b"))
    low, high = pair_key(user_a.id, user_b.id)

    async def seed(session):
        session.add(Friendship(user_a_id=uuid.UUID(low), user_b_id=uuid.UUID(high)))
        await session.commit()

    _run(seed)

    _login(client, user_a.email)
    page = client.get("/members/")
    client.post("/friends/block/", data={"blocked_id": str(user_b.id), "csrf_token": _csrf(page.text)})

    async def check(session):
        block = await session.scalar(
            select(UserBlock).where(UserBlock.blocker_id == user_a.id, UserBlock.blocked_id == user_b.id)
        )
        friendship = await session.scalar(select(Friendship))
        return block, friendship

    block, friendship = _run(check)
    assert block is not None
    assert friendship is None


def test_cannot_send_request_to_blocked_user():
    blocker = _seed_user(_addr("blocker"))
    blocked = _seed_user(_addr("blocked"))

    async def seed(session):
        session.add(UserBlock(blocker_id=blocker.id, blocked_id=blocked.id))
        await session.commit()

    _run(seed)

    async def act(session):
        b = await session.get(User, blocker.id)
        t = await session.get(User, blocked.id)
        return await friends.send_request(session, b, t)

    ok, msg = _run(act)
    assert ok is False
    assert "blocked" in msg.lower()
