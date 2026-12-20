"""Messaging privacy settings: /settings/privacy/."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.ratelimit import auth_only, limit
from app.core.templating import templates
from app.dependencies.auth import check_csrf, get_current_user
from app.models.user import User
from app.services.social_permissions import PRIVACY_EVERYONE, PRIVACY_FRIENDS_ONLY, PRIVACY_NOBODY

router = APIRouter(include_in_schema=False)

_VALID = {PRIVACY_EVERYONE, PRIVACY_FRIENDS_ONLY, PRIVACY_NOBODY}
_OPTIONS = [
    (PRIVACY_EVERYONE, "Everyone", "Any active member can start a conversation with you."),
    (PRIVACY_FRIENDS_ONLY, "Friends only", "Only accepted friends can message you."),
    (PRIVACY_NOBODY, "Nobody", "No one can start a new conversation with you."),
]


@router.get("/settings/", response_class=HTMLResponse)
async def settings_hub(request: Request, user: User = Depends(get_current_user)) -> HTMLResponse:
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    return templates.TemplateResponse(
        request,
        "community/settings_hub.html",
        {"page_title": "Settings", "flash_message": request.session.pop("flash_message", None)},
    )


@router.get("/settings/privacy/", response_class=HTMLResponse)
async def privacy_page(request: Request, user: User = Depends(get_current_user)) -> HTMLResponse:
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    current = user.message_privacy if user.message_privacy in _VALID else PRIVACY_EVERYONE
    return templates.TemplateResponse(
        request,
        "community/social_settings.html",
        {"page_title": "Messaging Privacy", "current": current, "options": _OPTIONS, "flash_message": request.session.pop("flash_message", None)},
    )


@router.post("/settings/privacy/", response_model=None)
@limit("20/hour", key_func=auth_only, scope="privacy_update", error_message="Too many settings changes. Try again later.")
async def privacy_save(
    request: Request,
    message_privacy: str = Form(...),
    csrf_token: str = Form(...),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    if message_privacy not in _VALID:
        request.session["flash_message"] = "Invalid privacy setting."
        return RedirectResponse("/settings/privacy/", status_code=303)
    user.message_privacy = message_privacy
    await session.commit()
    request.session["flash_message"] = "Messaging privacy updated."
    return RedirectResponse("/settings/privacy/", status_code=303)
