"""Server-Sent Events: the outbox, replay, dedupe, presence and live delivery.

Scenarios from the brief: auth, anon rejection, delivery, sender echo, ordering,
multiple conversations, typing (ephemeral, never replayed), presence + TTL
expiry, read receipts, delivery receipts, reconnect with Last-Event-ID,
missed-event recovery, duplicate prevention, blocking/privacy, cross-user
isolation, session expiry, CSRF rejection, multi-tab.
"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import events as ev
from app.core.database import SessionLocal
from app.core.events import format_sse, heartbeat, publish_event, replay_events
from app.core.security import hash_password
from app.main import app
from app.models.friends import UserBlock, UserPresence
from app.models.messaging import Message
from app.models.user import Role, User
from app.services import messaging, presence


def _addr(local: str) -> str:
    return f"{local}@example.com"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


def _seed_user(local: str, role: Role = Role.USER) -> User:
    async def run() -> User:
        async with SessionLocal() as session:
            user = User(
                email=_addr(local),
                password_hash=hash_password("password1234"),
                display_name=local,
                role=role,
            )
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


def _conversation(a: User, b: User):
    async def run():
        async with SessionLocal() as session:
            conv, _ = await messaging.get_or_create_conversation(session, a.id, b.id)
            return conv

    return asyncio.run(run())


def _send(sender: User, conv_id, content: str, client_msg_id: str | None = None):
    async def run():
        async with SessionLocal() as session:
            s = await session.get(User, sender.id)
            message, error = await messaging.send_message(session, s, conv_id, content, client_msg_id)
            assert not error, error
            return message

    return asyncio.run(run())


def _drain(queue, wanted: str, attempts: int = 6, timeout: float = 1.5):
    """Return the first event of the wanted type, or None."""

    async def run():
        for _ in range(attempts):
            try:
                event = await asyncio.wait_for(queue.get(), timeout)
            except asyncio.TimeoutError:
                break
            if event["type"] == wanted:
                return event
        return None

    return asyncio.run(run())


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------

def test_stream_returns_401_for_anonymous():
    with TestClient(app) as anon:
        r = anon.get("/api/events/stream")
        assert r.status_code == 401


def test_stream_sets_no_buffering_headers(client):
    user = _seed_user("sse_hdr")
    _login(client, user.email)
    with client.stream("GET", "/api/events/stream") as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers.get("x-accel-buffering") == "no"
        assert r.headers.get("cache-control") == "no-cache"


def test_stream_after_logout_returns_401(client):
    user = _seed_user("logout")
    _login(client, user.email)
    csrf = _csrf(client.get("/").text)
    client.post("/logout/", data={"csrf_token": csrf})
    assert client.get("/api/events/stream").status_code == 401


# --------------------------------------------------------------------------
# Delivery + sender echo
# --------------------------------------------------------------------------

def test_delivery_reaches_recipient_and_sender_gets_ack():
    alice = _seed_user("dlv_a")
    bob = _seed_user("dlv_b")
    conv = _conversation(alice, bob)

    bob_q = ev.dispatcher.subscribe(bob.id)
    alice_q = ev.dispatcher.subscribe(alice.id)
    message = _send(alice, conv.id, "hi")

    to_bob = _drain(bob_q, "message.new")
    to_alice = _drain(alice_q, "message.ack")
    ev.dispatcher.unsubscribe(bob.id, bob_q)
    ev.dispatcher.unsubscribe(alice.id, alice_q)

    assert to_bob is not None and to_bob["data"]["message_id"] == str(message.id)
    assert to_alice is not None and to_alice["data"]["message_id"] == str(message.id)


def test_events_for_other_conversations_stay_separate():
    alice = _seed_user("mc_a")
    bob = _seed_user("mc_b")
    carol = _seed_user("mc_c")
    conv_ab = _conversation(alice, bob)
    conv_ac = _conversation(alice, carol)

    bob_q = ev.dispatcher.subscribe(bob.id)
    carol_q = ev.dispatcher.subscribe(carol.id)
    _send(alice, conv_ab.id, "to bob")
    _send(alice, conv_ac.id, "to carol")

    to_bob = _drain(bob_q, "message.new")
    to_carol = _drain(carol_q, "message.new")
    ev.dispatcher.unsubscribe(bob.id, bob_q)
    ev.dispatcher.unsubscribe(carol.id, carol_q)

    assert to_bob["data"]["conversation_id"] == str(conv_ab.id)
    assert to_carol["data"]["conversation_id"] == str(conv_ac.id)


# --------------------------------------------------------------------------
# Ordering / replay
# --------------------------------------------------------------------------

def test_replay_returns_missed_events_in_order():
    alice = _seed_user("ord_a")
    bob = _seed_user("ord_b")
    conv = _conversation(alice, bob)

    first = _send(alice, conv.id, "one")
    _send(alice, conv.id, "two")
    _send(alice, conv.id, "three")

    async def replay():
        async with SessionLocal() as session:
            rows = await replay_events(session, bob.id, 0)
            return rows

    rows = asyncio.run(replay())
    first_event = next(r for r in rows if r.payload["message_id"] == str(first.id))

    async def after():
        async with SessionLocal() as session:
            return await replay_events(session, bob.id, first_event.id)

    missed = asyncio.run(after())
    contents = [r.payload["content"] for r in missed]
    assert contents == ["two", "three"]
    assert [r.id for r in missed] == sorted(r.id for r in missed)


# --------------------------------------------------------------------------
# Typing is ephemeral
# --------------------------------------------------------------------------

def test_typing_frame_has_no_event_id():
    assert "id:" not in format_sse("message.typing", {"typing": True})


def test_typing_never_lands_in_replay_log():
    alice = _seed_user("typ_a")
    bob = _seed_user("typ_b")
    conv = _conversation(alice, bob)
    ev.dispatcher.publish(bob.id, {"type": "message.typing", "data": {"conversation_id": str(conv.id)}})

    async def kinds():
        async with SessionLocal() as session:
            return [r.kind for r in await replay_events(session, bob.id, 0)]

    assert "message.typing" not in asyncio.run(kinds())


def test_typing_route_rejects_blocked_pair(client):
    sender = _seed_user("tb_a")
    recipient = _seed_user("tb_b")
    conv = _conversation(sender, recipient)

    async def block():
        async with SessionLocal() as session:
            session.add(UserBlock(blocker_id=recipient.id, blocked_id=sender.id))
            await session.commit()

    asyncio.run(block())
    _login(client, sender.email)
    csrf = _csrf(client.get("/").text)
    r = client.post(
        "/api/messages/typing",
        json={"conversation_id": str(conv.id), "typing": True, "csrf_token": csrf},
    )
    assert r.status_code == 403


# --------------------------------------------------------------------------
# Presence
# --------------------------------------------------------------------------

def test_live_connection_counts_as_online():
    user = _seed_user("pres_a")
    queue = ev.dispatcher.subscribe(user.id)

    async def check():
        async with SessionLocal() as session:
            return await presence.is_online_live(session, user.id)

    assert asyncio.run(check()) is True
    ev.dispatcher.unsubscribe(user.id, queue)


def test_presence_expires_without_connection_or_heartbeat():
    user = _seed_user("pres_b")

    async def check():
        async with SessionLocal() as session:
            await presence.touch(session, user.id)
            row = await session.scalar(select(UserPresence).where(UserPresence.user_id == user.id))
            row.last_seen_at = row.last_seen_at.replace(year=2000)
            await session.commit()
            return await presence.is_online_live(session, user.id)

    assert asyncio.run(check()) is False


# --------------------------------------------------------------------------
# Receipts
# --------------------------------------------------------------------------

def test_read_receipt_reaches_sender():
    alice = _seed_user("read_a")
    bob = _seed_user("read_b")
    conv = _conversation(alice, bob)
    message = _send(alice, conv.id, "read me")

    alice_q = ev.dispatcher.subscribe(alice.id)

    async def mark():
        async with SessionLocal() as session:
            return await messaging.mark_read(session, bob.id, conv.id, message.id)

    assert asyncio.run(mark()) is True
    event = _drain(alice_q, "message.read")
    ev.dispatcher.unsubscribe(alice.id, alice_q)

    assert event["data"]["message_id"] == str(message.id)
    assert event["data"]["reader_id"] == str(bob.id)


def test_delivery_receipt_set_when_recipient_connected():
    alice = _seed_user("rcpt_a")
    bob = _seed_user("rcpt_b")
    conv = _conversation(alice, bob)

    bob_q = ev.dispatcher.subscribe(bob.id)
    alice_q = ev.dispatcher.subscribe(alice.id)
    message = _send(alice, conv.id, "deliver")
    receipt = _drain(alice_q, "message.delivered")
    ev.dispatcher.unsubscribe(bob.id, bob_q)
    ev.dispatcher.unsubscribe(alice.id, alice_q)

    assert receipt is not None and receipt["data"]["message_id"] == str(message.id)

    async def delivered_at():
        async with SessionLocal() as session:
            return (await session.get(Message, message.id)).delivered_at

    assert asyncio.run(delivered_at()) is not None


def test_no_delivery_receipt_when_recipient_offline():
    alice = _seed_user("off_a")
    bob = _seed_user("off_b")
    conv = _conversation(alice, bob)

    message = _send(alice, conv.id, "nobody home")

    async def delivered_at():
        async with SessionLocal() as session:
            return (await session.get(Message, message.id)).delivered_at

    assert asyncio.run(delivered_at()) is None


# --------------------------------------------------------------------------
# Duplicates / isolation / CSRF
# --------------------------------------------------------------------------

def test_duplicate_dedupe_key_publishes_once():
    bob = _seed_user("dup_b")

    async def run():
        async with SessionLocal() as session:
            first = await publish_event(session, bob.id, "message.new", {"x": 1}, "dup:key")
            second = await publish_event(session, bob.id, "message.new", {"x": 1}, "dup:key")
            return first, second

    first, second = asyncio.run(run())
    assert first is not None
    assert second is None


def test_retried_send_with_same_client_id_is_one_message():
    alice = _seed_user("idem_a")
    bob = _seed_user("idem_b")
    conv = _conversation(alice, bob)

    first = _send(alice, conv.id, "once", client_msg_id="client-1")
    second = _send(alice, conv.id, "once", client_msg_id="client-1")
    assert first.id == second.id


def test_replay_is_scoped_to_the_recipient():
    bob = _seed_user("iso_b")
    carol = _seed_user("iso_c")

    async def run():
        async with SessionLocal() as session:
            await publish_event(session, bob.id, "message.new", {"m": "for bob"}, "iso:1")
            await publish_event(session, carol.id, "message.new", {"m": "for carol"}, "iso:2")

    asyncio.run(run())

    async def bob_rows():
        async with SessionLocal() as session:
            return [r.payload["m"] for r in await replay_events(session, bob.id, 0)]

    assert asyncio.run(bob_rows()) == ["for bob"]


def test_send_denied_by_privacy():
    sender = _seed_user("priv_a")
    recipient = _seed_user("priv_b")
    conv = _conversation(sender, recipient)

    async def lock():
        async with SessionLocal() as session:
            r = await session.get(User, recipient.id)
            r.message_privacy = "nobody"
            await session.commit()

    asyncio.run(lock())

    async def attempt():
        async with SessionLocal() as session:
            s = await session.get(User, sender.id)
            return await messaging.send_message(session, s, conv.id, "nope")

    message, error = asyncio.run(attempt())
    assert message is None and error


def test_api_route_rejects_bad_csrf(client):
    user = _seed_user("csrf_a")
    other = _seed_user("csrf_b")
    conv = _conversation(user, other)
    _login(client, user.email)

    r = client.post(
        "/api/messages/send",
        json={"conversation_id": str(conv.id), "content": "x", "client_msg_id": "c1", "csrf_token": "wrong"},
    )
    assert r.status_code == 403


def test_api_send_requires_sign_in(client):
    user = _seed_user("anon_send_a")
    other = _seed_user("anon_send_b")
    conv = _conversation(user, other)

    # No login: CSRF fails first because no session exists, which is the correct refusal.
    r = client.post(
        "/api/messages/send",
        json={"conversation_id": str(conv.id), "content": "x", "client_msg_id": "c2", "csrf_token": "x"},
    )
    assert r.status_code in (401, 403)


# --------------------------------------------------------------------------
# Multi-tab
# --------------------------------------------------------------------------

def test_every_open_tab_receives_the_event():
    alice = _seed_user("mt_a")
    bob = _seed_user("mt_b")
    conv = _conversation(alice, bob)

    tab_one = ev.dispatcher.subscribe(bob.id)
    tab_two = ev.dispatcher.subscribe(bob.id)
    _send(alice, conv.id, "multi")

    first = _drain(tab_one, "message.new")
    second = _drain(tab_two, "message.new")
    ev.dispatcher.unsubscribe(bob.id, tab_one)
    ev.dispatcher.unsubscribe(bob.id, tab_two)

    assert first["data"]["content"] == "multi"
    assert second["data"]["content"] == "multi"


# --------------------------------------------------------------------------
# Framing helpers
# --------------------------------------------------------------------------

def test_heartbeat_is_an_sse_comment():
    assert heartbeat() == ": ping\n\n"


def test_format_sse_includes_id_and_payload():
    frame = format_sse("message.new", {"a": 1}, event_id=42)
    assert frame.startswith("id: 42\n")
    assert "event: message.new\n" in frame
    assert json.loads(frame.split("data: ", 1)[1].strip()) == {"a": 1}


# --- edit: no age limit (old messages stay editable) ---


def test_edit_allowed_on_old_message():
    """An author can edit a message of any age; only the author, and not a deleted one."""
    from datetime import timedelta

    alice = _seed_user("edit_old_a")
    bob = _seed_user("edit_old_b")
    conv = _conversation(alice, bob)
    msg = _send(alice, conv.id, "original")

    # Backdate it well past the old 15-minute window.
    async def backdate(session):
        m = await session.get(Message, msg.id)
        m.created_at = m.created_at - timedelta(days=30)
        await session.commit()
        return m

    _run(backdate)

    ok, error = _run(lambda s: messaging.edit_message(s, alice, msg.id, "edited late"))
    assert ok, error
    refreshed = _run(lambda s: s.get(Message, msg.id))
    assert refreshed.content == "edited late"
    assert refreshed.edited_at is not None

    # Someone else still cannot edit it.
    ok2, error2 = _run(lambda s: messaging.edit_message(s, bob, msg.id, "hijack"))
    assert not ok2 and "own" in error2.lower()


# --- history paging: scroll-to-top walks the whole thread, no gaps, no dupes ---


def test_history_paging_walks_back_without_gaps_or_duplicates():
    alice = _seed_user("hist_page_a")
    bob = _seed_user("hist_page_b")
    conv = _conversation(alice, bob)

    total = messaging.HISTORY_PAGE_SIZE * 2 + 5
    for i in range(total):
        _send(alice, conv.id, f"m{i}", client_msg_id=f"p{i}")

    async def walk(session):
        seen, before, pages = [], None, 0
        while True:
            page = await messaging.load_history(session, conv.id, alice.id, before=before)
            if not page:
                break
            pages += 1
            # Chronological within a page.
            assert [m.created_at for m in page] == sorted(m.created_at for m in page)
            seen = [m.id for m in page] + seen
            before = page[0].id
            if len(page) < messaging.HISTORY_PAGE_SIZE:
                break
        return seen, pages

    seen, pages = _run(walk)
    assert len(seen) == total, f"expected {total} messages across pages, got {len(seen)}"
    assert len(set(seen)) == total, "paging returned a duplicate message"
    assert pages >= 3, "expected the thread to span more than two pages"


# --- retention: old events are pruned, fresh ones survive ---


def test_prune_drops_only_events_past_retention():
    alice = _seed_user("prune_a")
    bob = _seed_user("prune_b")

    async def run(session):
        old = await publish_event(session, alice.id, "message.new", {"x": 1}, "prune:old", event_dispatcher=ev.InMemoryDispatcher())
        fresh = await publish_event(session, alice.id, "message.new", {"x": 2}, "prune:fresh", event_dispatcher=ev.InMemoryDispatcher())
        old.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=ev.EVENT_RETENTION_DAYS + 1)
        await session.commit()
        removed = await ev.prune_events(session)
        assert removed >= 1
        left = list((await session.scalars(select(ev.MessageEvent.id))).all())
        assert fresh.id in left
        assert old.id not in left

    _run(run)

