"""Friends, friend requests, and blocking management."""

import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.ratelimit import auth_only, limit
from app.core.templating import templates
from app.dependencies.auth import check_csrf, get_current_user
from app.models.friends import FriendRequest, FriendRequestStatus, Friendship, UserBlock
from app.models.user import User
from app.services import friends, notifications, presence, social_permissions
from app.models.messaging import NotificationType
import json

router = APIRouter(include_in_schema=False)


def _safe_referer(request: Request) -> str:
    """Validate Referer header to prevent open redirects. Only same-site relative paths allowed."""
    referer = request.headers.get("referer", "/members/")
    if not referer or "\\" in referer or any(ord(ch) < 32 for ch in referer):
        return "/members/"
    parsed = urlparse(referer)
    if parsed.scheme or parsed.netloc or not referer.startswith("/"):
        return "/members/"
    return referer


@router.get("/friends/", response_class=HTMLResponse)
async def friends_list(
    request: Request, q: str = Query(""), user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    """List accepted friends with search, online status, and actions."""
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    # Friendship pairs where user is either user_a or user_b
    stmt = select(Friendship).where(or_(Friendship.user_a_id == user.id, Friendship.user_b_id == user.id))
    rows = (await session.scalars(stmt)).all()
    friend_ids = [f.user_b_id if f.user_a_id == user.id else f.user_a_id for f in rows]
    users = {u.id: u for u in (await session.scalars(select(User).where(User.id.in_(friend_ids)))).all()}
    online_map = await presence.is_online_live_many(session, list(users))

    friend_list = []
    for friendship, friend_id in zip(rows, friend_ids):
        friend = users.get(friend_id)
        if friend is None or not friend.is_active:
            continue
        if q.strip() and q.lower() not in (friend.display_name or "").lower():
            continue
        friend_list.append({
            "user": friend,
            "friendship": friendship,
            "online": online_map.get(friend.id, False),
        })

    friend_list.sort(key=lambda x: x["user"].display_name or x["user"].email)
    return templates.TemplateResponse(
        request,
        "community/friends.html",
        {"page_title": "Friends", "friends": friend_list, "query": q, "flash_message": request.session.pop("flash_message", None)},
    )


@router.get("/friends/requests/", response_class=HTMLResponse)
async def friend_requests(
    request: Request, user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    """Incoming and outgoing pending friend requests."""
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    incoming = (
        await session.scalars(
            select(FriendRequest)
            .where(FriendRequest.recipient_id == user.id, FriendRequest.status == FriendRequestStatus.PENDING)
            .order_by(FriendRequest.created_at.desc())
        )
    ).all()
    outgoing = (
        await session.scalars(
            select(FriendRequest)
            .where(FriendRequest.requester_id == user.id, FriendRequest.status == FriendRequestStatus.PENDING)
            .order_by(FriendRequest.created_at.desc())
        )
    ).all()

    requester_ids = {req.requester_id for req in incoming}
    recipient_ids = {req.recipient_id for req in outgoing}
    users = {
        u.id: u
        for u in (
            await session.scalars(select(User).where(User.id.in_(requester_ids | recipient_ids)))
        ).all()
    }
    incoming_enriched = [
        {"request": req, "user": users[req.requester_id]} for req in incoming if req.requester_id in users
    ]
    outgoing_enriched = [
        {"request": req, "user": users[req.recipient_id]} for req in outgoing if req.recipient_id in users
    ]

    return templates.TemplateResponse(
        request,
        "community/friend_requests.html",
        {
            "page_title": "Friend Requests",
            "incoming": incoming_enriched,
            "outgoing": outgoing_enriched,
            "flash_message": request.session.pop("flash_message", None),
        },
    )


@router.post("/friends/send/", response_model=None)
@limit("30/hour", key_func=auth_only, scope="friend_send", error_message="Too many friend requests. Try again later.")
async def send_friend_request(
    request: Request,
    recipient_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    recipient = await session.get(User, uuid.UUID(recipient_id))
    if recipient is None:
        request.session["flash_message"] = "Member not found."
        return RedirectResponse(_safe_referer(request), status_code=303)

    ok, msg = await friends.send_request(session, user, recipient)
    if ok and msg == "friendship_created":
        # Reciprocal request accepted
        await notifications.create_notification(session, recipient.id, NotificationType.FRIEND_REQUEST_ACCEPTED, user.id)
        await session.commit()
        request.session["flash_message"] = "Friendship created!"
    elif ok:
        await notifications.create_notification(session, recipient.id, NotificationType.FRIEND_REQUEST_RECEIVED, user.id)
        await session.commit()
        request.session["flash_message"] = "Friend request sent."
    else:
        request.session["flash_message"] = msg
    return RedirectResponse(_safe_referer(request), status_code=303)


@router.post("/friends/accept/", response_model=None)
@limit("20/hour", key_func=auth_only, scope="friend_accept", error_message="Too many friend actions. Try again later.")
async def accept_friend_request(
    request: Request,
    request_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    ok, msg = await friends.accept_request(session, user, uuid.UUID(request_id))
    if ok:
        # Notify the requester
        req = await session.get(FriendRequest, uuid.UUID(request_id))
        if req:
            await notifications.create_notification(session, req.requester_id, NotificationType.FRIEND_REQUEST_ACCEPTED, user.id)
            await session.commit()
    request.session["flash_message"] = msg
    return RedirectResponse("/friends/requests/", status_code=303)


@router.post("/friends/reject/", response_model=None)
@limit("30/hour", key_func=auth_only, scope="friend_reject")
async def reject_friend_request(
    request: Request,
    request_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    ok, msg = await friends.reject_request(session, user, uuid.UUID(request_id))
    request.session["flash_message"] = msg
    return RedirectResponse("/friends/requests/", status_code=303)


@router.post("/friends/cancel/", response_model=None)
@limit("30/hour", key_func=auth_only, scope="friend_cancel")
async def cancel_friend_request(
    request: Request,
    request_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    ok, msg = await friends.cancel_request(session, user, uuid.UUID(request_id))
    request.session["flash_message"] = msg
    return RedirectResponse("/friends/requests/", status_code=303)


@router.post("/friends/remove/", response_model=None)
@limit("30/hour", key_func=auth_only, scope="friend_remove")
async def remove_friend_action(
    request: Request,
    friend_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    ok, msg = await friends.remove_friend(session, user, uuid.UUID(friend_id))
    request.session["flash_message"] = msg
    return RedirectResponse("/friends/", status_code=303)


@router.get("/friends/blocked/", response_class=HTMLResponse)
async def blocked_list(
    request: Request, user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    blocks = (
        await session.scalars(select(UserBlock).where(UserBlock.blocker_id == user.id).order_by(UserBlock.created_at.desc()))
    ).all()
    users = {
        u.id: u
        for u in (
            await session.scalars(select(User).where(User.id.in_({b.blocked_id for b in blocks})))
        ).all()
    }
    blocked = [{"block": block, "user": users[block.blocked_id]} for block in blocks if block.blocked_id in users]

    return templates.TemplateResponse(
        request,
        "community/blocked_users.html",
        {"page_title": "Blocked Users", "blocked": blocked, "flash_message": request.session.pop("flash_message", None)},
    )


@router.post("/friends/block/", response_model=None)
@limit("30/hour", key_func=auth_only, scope="friend_block")
async def block_user_action(
    request: Request,
    blocked_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    ok, msg = await friends.block_user(session, user, uuid.UUID(blocked_id))
    request.session["flash_message"] = msg
    return RedirectResponse(_safe_referer(request), status_code=303)


@router.post("/friends/unblock/", response_model=None)
@limit("30/hour", key_func=auth_only, scope="friend_unblock")
async def unblock_user_action(
    request: Request,
    blocked_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    ok, msg = await friends.unblock_user(session, user, uuid.UUID(blocked_id))
    request.session["flash_message"] = msg
    return RedirectResponse("/friends/blocked/", status_code=303)
