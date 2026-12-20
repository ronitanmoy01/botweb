"""In-app social notifications: list, unread count, mark read."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.ratelimit import auth_only, limit
from app.core.templating import templates
from app.dependencies.auth import check_csrf, get_current_user
from app.models.user import User
from app.services import notifications

router = APIRouter(include_in_schema=False)


@router.get("/notifications/", response_class=HTMLResponse)
async def notification_list(
    request: Request, user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    items = await notifications.list_notifications(session, user.id)
    unread = await notifications.unread_count(session, user.id)
    return templates.TemplateResponse(
        request,
        "community/notifications.html",
        {"page_title": "Notifications", "notifications": items, "unread": unread},
    )


@router.get("/notifications/unread/")
@limit("120/minute", key_func=auth_only, scope="notifications_unread")
async def unread_counts(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    """Header badge counts, polled by the chat client after a read so the badge clears."""
    if user is None:
        return JSONResponse({"unread_messages": 0, "unread_notifications": 0})
    from app.services import messaging

    return JSONResponse(
        {
            "unread_messages": await messaging.unread_count(session, user.id),
            "unread_notifications": await notifications.unread_count(session, user.id),
        }
    )


@router.post("/notifications/read/", response_model=None)
@limit("120/minute", key_func=auth_only, scope="notifications_read")
async def mark_notification_read(
    request: Request,
    notification_id: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    import uuid

    await notifications.mark_read(session, user.id, uuid.UUID(notification_id))
    return RedirectResponse("/notifications/", status_code=303)


@router.post("/notifications/read-all/", response_model=None)
@limit("60/minute", key_func=auth_only, scope="notifications_read_all")
async def mark_all_notifications_read(
    request: Request,
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    await notifications.mark_all_read(session, user.id)
    return RedirectResponse("/notifications/", status_code=303)
