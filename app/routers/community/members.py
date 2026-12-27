"""Member discovery: paginated directory with search, friend/block status, action buttons."""

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.templating import templates
from app.dependencies.auth import get_current_user
from app.models.friends import FriendRequest, FriendRequestStatus
from app.models.user import User
from app.services import presence, social_permissions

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
    ids = [m.id for m in members_rows]

    # One batched lookup per relation instead of three queries per member card.
    blocked: set = set()
    friends: set = set()
    pending: dict = {}
    if user is not None and ids:
        blocked = await social_permissions.blocked_ids(session, user.id, ids)
        friends = await social_permissions.friendship_ids(session, user.id, ids)
        requests = (
            await session.scalars(
                select(FriendRequest).where(
                    FriendRequest.status == FriendRequestStatus.PENDING,
                    FriendRequest.requester_id.in_([user.id, *ids]),
                    FriendRequest.recipient_id.in_([user.id, *ids]),
                )
            )
        ).all()
        for req in requests:
            other = req.recipient_id if req.requester_id == user.id else req.requester_id
            pending[other] = "request_sent" if req.requester_id == user.id else "request_received"
    online_map = await presence.is_online_live_many(session, ids)

    members = []
    for member in members_rows:
        is_self = user is not None and user.id == member.id
        if user is not None and not is_self and member.id in blocked:
            continue  # blocked or hidden
        status = "none"
        message_allowed = False
        if user is not None and not is_self:
            if member.id in blocked:
                status = "blocked"
            elif member.id in friends:
                status = "friends"
            else:
                status = pending.get(member.id, "none")
            # Independent of friendship: block and the recipient's privacy setting
            # decide whether a Message button is shown (mirrors can_message).
            privacy = social_permissions.privacy_of(member)
            message_allowed = not (
                member.id in blocked
                or privacy == social_permissions.PRIVACY_NOBODY
                or (privacy == social_permissions.PRIVACY_FRIENDS_ONLY and member.id not in friends)
            )
        # The viewer is live right now (they just made this request), so their own
        # dot is green even before the new page's SSE stream reconnects.
        is_online = is_self or online_map.get(member.id, False)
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
