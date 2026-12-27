from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.database import get_session
from app.core.ratelimit import auth_only, limit
from app.core.templating import templates
from app.dependencies.auth import check_csrf, get_csrf_token, get_current_user
from app.models.catalog import Comment, Favorite, Review, Watchlist
from app.models.community import PointsReason
from app.models.user import User
from app.services import points, reputation, site_settings
from app.services.admin_log import log_action

router = APIRouter(include_in_schema=False)

_URL = "/profile/"
_EDIT_URL = "/profile/edit/"


@router.get("/profile/edit/", response_class=HTMLResponse, response_model=None)
async def edit_profile(request: Request, user: User | None = Depends(get_current_user)) -> HTMLResponse:
    """The profile editing page: display name now, email change when that lands."""
    if user is None:
        return RedirectResponse("/login/", status_code=303)
    return templates.TemplateResponse(
        request,
        "auth/edit_profile.html",
        {
            "page_title": "Edit profile",
            "user": user,
            "csrf_token": get_csrf_token(request),
            "flash_message": request.session.pop("flash_message", None),
        },
    )


@router.post("/profile/name/", response_model=None)
@limit("10/hour", key_func=auth_only, scope="profile_name", error_message="Too many profile updates. Try again later.")
async def change_name(
    request: Request,
    display_name: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """A member edits their own display name, the name shown next to their posts."""
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    name = display_name.strip()
    if not 2 <= len(name) <= 100:
        # Only the edit page has the form, so this flash is only ever read there.
        request.session["flash_message"] = "Display names need 2 to 100 characters."
        return RedirectResponse(_EDIT_URL, status_code=303)
    if name == user.display_name:
        request.session["flash_message"] = "That is already your display name."
        return RedirectResponse(_EDIT_URL, status_code=303)

    # Changing the display name may cost points (site setting, default free).
    cost = int(
        await site_settings.get_value(
            session, site_settings.POINTS_PER_NAME_CHANGE,
            str(get_settings().points_per_name_change),
        )
    )
    if cost > 0:
        if not points.can_invite(user, cost):  # spendable balance: balance - reserved
            request.session["flash_message"] = f"You need {cost:,} points to change your display name."
            return RedirectResponse(_EDIT_URL, status_code=303)
        # Idempotency: a retried request with the same key must not be re-charged
        # nor re-committed. charge() returns False when the key was already used.
        if not await points.charge(
            session, user, cost, PointsReason.NAME_CHANGE,
            f"name_change:{user.id}:{name.lower()}",
            reference_type="user", reference_id=user.id,
        ):
            request.session["flash_message"] = "That change was already applied."
            return RedirectResponse(_EDIT_URL, status_code=303)

    log_action(session, user, "user.display_name_changed", target=user.email, detail=f"{user.display_name} -> {name}")
    user.display_name = name
    await session.commit()
    request.session["flash_message"] = "Display name updated."
    return RedirectResponse(_EDIT_URL, status_code=303)


@router.post("/profile/avatar/", response_model=None)
@limit("5/hour", key_func=auth_only, scope="profile_avatar", error_message="Too many avatar changes. Try again later.")
async def update_avatar(
    request: Request,
    avatar_url: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Update the user's avatar URL."""
    from datetime import datetime, timezone
    from app.services import avatar_service
    check_csrf(request, csrf_token)
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    url = avatar_url.strip()
    if url:
        validated = avatar_service.validate_avatar_url(url)
        if not validated:
            request.session["flash_message"] = "Invalid avatar URL. Use a valid HTTPS image URL."
            return RedirectResponse(_EDIT_URL, status_code=303)
        user.avatar_url = validated
        user.avatar_source = "custom_url"
    else:
        user.avatar_url = None
        user.avatar_source = None
    user.avatar_updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.commit()
    request.session["flash_message"] = "Avatar updated." if url else "Avatar reset to default."
    return RedirectResponse(_EDIT_URL, status_code=303)


@router.get("/profile/", response_class=HTMLResponse, response_model=None)
async def profile(
    request: Request, user: User | None = Depends(get_current_user), session: AsyncSession = Depends(get_session)
):
    if user is None:
        return RedirectResponse("/login/", status_code=303)

    favorites_count = await session.scalar(select(func.count(Favorite.id)).where(Favorite.user_id == user.id))
    watchlist_count = await session.scalar(select(func.count(Watchlist.id)).where(Watchlist.user_id == user.id))
    reviews_count = await session.scalar(select(func.count(Review.id)).where(Review.user_id == user.id))
    comments_count = await session.scalar(select(func.count(Comment.id)).where(Comment.author_id == user.id))

    recent_favorites = (
        await session.scalars(
            select(Favorite)
            .where(Favorite.user_id == user.id)
            .order_by(Favorite.created_at.desc())
            .limit(6)
        )
    ).all()

    recent_reviews = (
        await session.scalars(
            select(Review)
            .where(Review.user_id == user.id)
            .options(selectinload(Review.movie), selectinload(Review.series))
            .order_by(Review.created_at.desc())
            .limit(3)
        )
    ).all()

    recent_comments = (
        await session.scalars(
            select(Comment)
            .where(Comment.author_id == user.id)
            .order_by(Comment.created_at.desc())
            .limit(3)
        )
    ).all()

    return templates.TemplateResponse(
        request,
        "auth/profile.html",
        {
            "page_title": "Profile",
            "user": user,
            "csrf_token": get_csrf_token(request),
            "flash_message": request.session.pop("flash_message", None),
            "favorites_count": favorites_count,
            "watchlist_count": watchlist_count,
            "reviews_count": reviews_count,
            "comments_count": comments_count,
            "recent_favorites": recent_favorites,
            "recent_reviews": recent_reviews,
            "recent_comments": recent_comments,
            # Points are the community currency; the profile is where a member checks them.
            "level": reputation.level_for_user(user),
            "level_progress": reputation.level_progress(user),
            "points_available": int(user.points_balance) - int(user.points_reserved),
        },
    )
