"""Private messaging: inbox, conversation view, send, history, read, mute, search, delete."""

import json
import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.ratelimit import auth_only, limit
from app.core.templating import templates
from app.dependencies.auth import check_csrf, get_current_user
from app.models.messaging import Conversation, ConversationMember, Message, MessageDeletion
from app.models.user import User
from app.routers.community.api_messages import _send_rate_limit
from app.services import friends, messaging, reports, social_permissions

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


@router.get("/messages/", response_class=HTMLResponse)
async def inbox(
    request: Request, q: str = Query(""), user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    conversations = await messaging.inbox(session, user.id, q)
    return templates.TemplateResponse(
        request, "messaging/inbox.html", {"page_title": "Messages", "conversations": conversations, "query": q}
    )


# Static path must be declared before /messages/{recipient_id}/ or it never matches.
@router.get("/messages/search/", response_class=HTMLResponse)
@limit("30/minute", key_func=auth_only, scope="message_search")
async def message_search(
    request: Request,
    q: str = Query(""),
    page: int = Query(1, ge=1),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    results, total = await messaging.search_messages(session, user.id, q, page=page)
    return templates.TemplateResponse(
        request,
        "messaging/search.html",
        {"page_title": "Search Messages", "results": results, "total": total, "query": q, "page": page},
    )


@router.get("/messages/{recipient_id}/", response_class=HTMLResponse)
async def conversation_view(
    request: Request,
    recipient_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    try:
        other_id = uuid.UUID(recipient_id)
    except (ValueError, TypeError):
        return RedirectResponse("/messages/", status_code=303)
    other = await session.get(User, other_id)
    if other is None or not other.is_active:
        request.session["flash_message"] = "Member not found."
        return RedirectResponse("/messages/", status_code=303)
    # A blocked member cannot open a conversation (or see any history).
    if await social_permissions.is_blocked(session, user.id, other_id):
        request.session["flash_message"] = "You cannot message this member."
        return RedirectResponse("/messages/", status_code=303)

    conversation, _created = await messaging.get_or_create_conversation(session, user.id, other_id)
    if conversation is None:
        request.session["flash_message"] = "Cannot start a conversation with yourself."
        return RedirectResponse("/messages/", status_code=303)

    history = await messaging.load_history(session, conversation.id, user.id)
    member = await messaging.member_of(session, conversation.id, user.id)
    from app.services import presence
    other_online = await presence.is_online_live(session, other.id)
    # Viewing the conversation marks it read: advance the cursor to the newest
    # message from the other participant, so the header unread badge clears.
    for msg in reversed(history):
        if msg.sender_id != user.id:
            await messaging.mark_read(session, user.id, conversation.id, msg.id)
            break
    # Opening the conversation means the user has seen the new messages, so clear
    # that conversation's unread-message notifications from the header badge.
    from app.services import notifications
    await notifications.mark_conversation_notifications_read(session, user.id, conversation.id)
    return templates.TemplateResponse(
        request,
        "messaging/conversation.html",
        {
            "page_title": f"Chat with {other.display_name or other.email.split('@')[0]}",
            "conversation": conversation,
            "other": other,
            "messages": history,
            "muted": bool(member and member.muted),
            "other_online": other_online,
        },
    )


@router.get("/messages/{recipient_id}/history/", response_class=HTMLResponse)
async def history_partial(
    request: Request,
    recipient_id: str,
    before: str = Query(""),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    if user is None:
        return HTMLResponse("", status_code=401)
    try:
        other_id = uuid.UUID(recipient_id)
    except (ValueError, TypeError):
        return HTMLResponse("", status_code=404)
    # Block check: prevent blocked users from paging through message history
    if await social_permissions.is_blocked(session, user.id, other_id):
        return HTMLResponse("", status_code=403)
    conversation, _created = await messaging.get_or_create_conversation(session, user.id, other_id)
    if conversation is None:
        return HTMLResponse("", status_code=404)
    try:
        before_id = uuid.UUID(before) if before else None
    except (ValueError, TypeError):
        return HTMLResponse("", status_code=404)
    older = await messaging.load_history(session, conversation.id, user.id, before=before_id)
    return templates.TemplateResponse(
        request, "messaging/partials/message_list.html", {"messages": older, "conversation": conversation}
    )


@router.post("/messages/{recipient_id}/send/", response_model=None)
@limit("30/minute;300/hour", key_func=auth_only, scope="message_send", error_message="You're sending messages too fast. Slow down a little.")
async def send_message_action(
    request: Request,
    recipient_id: str,
    content: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    try:
        other_id = uuid.UUID(recipient_id)
    except (ValueError, TypeError):
        return RedirectResponse("/messages/", status_code=303)
    if not _send_rate_limit(user.id):
        return RedirectResponse(f"/messages/{recipient_id}/", status_code=303)
    conversation, _created = await messaging.get_or_create_conversation(session, user.id, other_id)
    if conversation is not None:
        await messaging.send_message(session, user, conversation.id, content)
    return RedirectResponse(f"/messages/{recipient_id}/", status_code=303)


@router.post("/messages/{recipient_id}/read/", response_model=None)
@limit("120/minute", key_func=auth_only, scope="message_read")
async def mark_read_action(
    request: Request,
    recipient_id: str,
    message_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    try:
        other_id = uuid.UUID(recipient_id)
    except (ValueError, TypeError):
        return RedirectResponse("/messages/", status_code=303)
    conversation, _created = await messaging.get_or_create_conversation(session, user.id, other_id)
    if conversation is not None:
        await messaging.mark_read(session, user.id, conversation.id, uuid.UUID(message_id))
        # Mark related new_message notifications as read
        from app.models.messaging import NotificationType
        from app.services import notifications
        await notifications.mark_conversation_notifications_read(session, user.id, conversation.id)
    return RedirectResponse(f"/messages/{recipient_id}/", status_code=303)


@router.post("/messages/{recipient_id}/mute/", response_model=None)
@limit("30/hour", key_func=auth_only, scope="message_mute")
async def mute_action(
    request: Request,
    recipient_id: str,
    muted: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    try:
        other_id = uuid.UUID(recipient_id)
    except (ValueError, TypeError):
        return RedirectResponse("/messages/", status_code=303)
    conversation, _created = await messaging.get_or_create_conversation(session, user.id, other_id)
    if conversation is not None:
        await messaging.set_muted(session, user.id, conversation.id, muted == "1")
    return RedirectResponse(f"/messages/{recipient_id}/", status_code=303)


@router.post("/messages/{recipient_id}/delete/", response_model=None)
@limit("20/minute", key_func=auth_only, scope="message_delete")
async def delete_message_action(
    request: Request,
    recipient_id: str,
    message_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    try:
        other_id = uuid.UUID(recipient_id)
    except (ValueError, TypeError):
        return RedirectResponse("/messages/", status_code=303)
    conversation, _created = await messaging.get_or_create_conversation(session, user.id, other_id)
    if conversation is not None:
        await messaging.delete_for_me(session, user.id, uuid.UUID(message_id))
    return RedirectResponse(f"/messages/{recipient_id}/", status_code=303)


@router.post("/report/user/", response_model=None)
@limit("10/hour", key_func=auth_only, scope="report_user", error_message="Too many reports. Try again later.")
async def report_user(
    request: Request,
    reported_user_id: str = Form(...),
    reason: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    """Report a member's profile from their public page. CSRF-protected."""
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    try:
        target_id = uuid.UUID(reported_user_id)
    except (ValueError, TypeError):
        request.session["flash_message"] = "Invalid member."
        return RedirectResponse("/members/", status_code=303)
    ok, msg = await reports.create_user_report(session, user, target_id, reason)
    request.session["flash_message"] = msg if not ok else "Report submitted. Moderators will review it."
    return RedirectResponse(_safe_referer(request), status_code=303)
