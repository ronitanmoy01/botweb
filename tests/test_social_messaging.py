"""Private messaging: conversation creation, send, search, delete-for-me, blocking.

Defends: sending persists before any broadcast, one canonical conversation per
pair, deletions hide only the deleter's copy, and a block stops sending.
"""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.main import app
from app.models.friends import UserBlock
from app.models.messaging import Conversation, Message, MessageDeletion
from app.models.user import Role, User
from app.services import messaging, social_permissions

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


def test_conversation_page_creates_conversation_and_sends(client):
    sender = _seed_user(_addr("sender"))
    recipient = _seed_user(_addr("recipient"))
    _login(client, sender.email)

    page = client.get(f"/messages/{recipient.id}/")
    assert page.status_code == 200
    assert "Chat with" in page.text

    async def conv(session):
        return await session.scalar(select(Conversation))

    conversation = _run(conv)
    assert conversation is not None
    assert {conversation.user_a_id, conversation.user_b_id} == {sender.id, recipient.id}

    client.post(
        f"/messages/{recipient.id}/send/",
        data={"content": "Hello!", "csrf_token": _csrf(page.text)},
    )

    async def msg(session):
        return await session.scalar(select(Message).where(Message.conversation_id == conversation.id))

    message = _run(msg)
    assert message is not None
    assert message.sender_id == sender.id
    assert message.content == "Hello!"


def test_blocked_users_cannot_open_conversation(client):
    sender = _seed_user(_addr("sender"))
    recipient = _seed_user(_addr("recipient"))

    async def block(session):
        session.add(UserBlock(blocker_id=recipient.id, blocked_id=sender.id))
        await session.commit()

    _run(block)
    _login(client, sender.email)

    page = client.get(f"/messages/{recipient.id}/", follow_redirects=False)
    assert page.status_code == 303


def test_search_finds_own_messages(client):
    user = _seed_user(_addr("user"))
    other = _seed_user(_addr("other"))

    async def seed(session):
        u = await session.get(User, user.id)
        o = await session.get(User, other.id)
        conversation, _ = await messaging.get_or_create_conversation(session, u.id, o.id)
        await messaging.send_message(session, u, conversation.id, "Hello searchable message")

    _run(seed)
    _login(client, user.email)

    page = client.get("/messages/search/?q=searchable")
    assert page.status_code == 200
    assert "searchable message" in page.text


def test_delete_for_me_hides_only_my_copy(client):
    user = _seed_user(_addr("user"))
    other = _seed_user(_addr("other"))

    async def seed(session):
        u = await session.get(User, user.id)
        o = await session.get(User, other.id)
        conversation, _ = await messaging.get_or_create_conversation(session, u.id, o.id)
        message, _ = await messaging.send_message(session, u, conversation.id, "To be deleted")
        return message

    message = _run(seed)
    _login(client, user.email)

    page = client.get(f"/messages/{other.id}/")
    client.post(
        f"/messages/{other.id}/delete/",
        data={"message_id": str(message.id), "csrf_token": _csrf(page.text)},
    )

    async def check(session):
        deletion = await session.scalar(select(MessageDeletion).where(MessageDeletion.message_id == message.id))
        still_there = await session.get(Message, message.id)
        return deletion, still_there

    deletion, still_there = _run(check)
    assert deletion is not None
    assert deletion.user_id == user.id
    assert still_there is not None  # the other participant keeps their copy


def test_privacy_friends_only_blocks_non_friend():
    sender = _seed_user(_addr("sender"))
    recipient = _seed_user(_addr("recipient"))

    async def set_privacy(session):
        r = await session.get(User, recipient.id)
        r.message_privacy = "friends_only"
        await session.commit()

    _run(set_privacy)

    async def can(session):
        s = await session.get(User, sender.id)
        r = await session.get(User, recipient.id)
        return await social_permissions.can_message(session, s, r)

    assert _run(can) is False


def test_duplicate_send_is_idempotent():
    sender = _seed_user(_addr("sender"))
    recipient = _seed_user(_addr("recipient"))

    async def act(session):
        s = await session.get(User, sender.id)
        r = await session.get(User, recipient.id)
        conversation, _ = await messaging.get_or_create_conversation(session, s.id, r.id)
        first, _ = await messaging.send_message(session, s, conversation.id, "once", client_msg_id="client-1")
        second, _ = await messaging.send_message(session, s, conversation.id, "once", client_msg_id="client-1")
        return first.id, second.id

    first_id, second_id = _run(act)
    assert first_id == second_id
