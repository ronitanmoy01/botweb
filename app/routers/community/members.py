"""Member discovery: paginated directory with search, friend/block status, action buttons."""

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.templating import templates
from app.dependencies.auth import get_current_user
from app.models.user import User
from app.services import friends, presence, social_permissions

router = APIRouter(include_in_schema=False)
PER_PAGE = 24


@router.get("/members/", response_class=HTMLResponse)
async def members_list(
    request: Request,
    q: str = Query(""),
    page: int = Query(1, ge=1),
    online: bool = Query(False),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Public member directory with search, roles, online status, and action buttons."""
    stmt = select(User).where(User.is_active.is_(True))
    if q.strip():
        stmt = stmt.where(User.display_name.ilike(f"%{q.strip()}%"))
    stmt = stmt.order_by(User.created_at.desc()).offset((page - 1) * PER_PAGE).limit(PER_PAGE)
    members_rows = (await session.scalars(stmt)).all()

    # Enrich each member with status relative to the viewer.
    members = []
    for member in members_rows:
        if user is not None and not await social_permissions.can_view_member(session, user, member):
            continue  # blocked or hidden
        status = "none"
        message_allowed = False
        if user is not None and user.id != member.id:
            status = await friends.status_between(session, user.id, member.id)
            # Independent of friendship: block, self, and the recipient's privacy
            # setting decide whether a Message button is shown.
            message_allowed = await social_permissions.can_message(session, user, member)
        # The viewer is live right now (they just made this request), so their own
        # dot is green even before the new page's SSE stream reconnects.
        is_online = (user is not None and member.id == user.id) or await presence.is_online_live(session, member.id)
        if online and not is_online:
            continue
        members.append({
            "user": member,
            "status": status,
            "message_allowed": message_allowed,
            "online": is_online,
        })

    return templates.TemplateResponse(
        request,
        "community/members.html",
        {
            "page_title": "Online Members" if online else "Members",
            "members": members,
            "query": q,
            "page": page,
            "per_page": PER_PAGE,
            "online_only": online,
            "online_count": sum(1 for m in members if m["online"]),
        },
    )
