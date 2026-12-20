"""Public member profile: work a member has actually contributed, plus rank.

This is the reputation face of the site — anyone can view it, only no-indexed
accounts are hidden. It shows active points, the current level, and the leaderboard
standing so a visitor sees the member's standing without signing in.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.ratelimit import limit, per_ip
from app.core.templating import templates
from app.dependencies.auth import get_current_user
from app.models.community import Contribution, ContributionStatus
from app.models.user import User
from app.services import friends, reputation
from app.services.social_permissions import can_message, can_view_member

router = APIRouter(include_in_schema=False)


@router.get("/member/{username}/", response_class=HTMLResponse)
@limit("120/minute", key_func=per_ip, scope="public_profile")
async def member_profile(
    request: Request,
    username: str,
    session: AsyncSession = Depends(get_session),
    current_user: User | None = Depends(get_current_user),
) -> HTMLResponse:
    user = await session.scalar(select(User).where(User.display_name == username))
    if user is None or not user.is_active:
        raise HTTPException(status_code=404, detail="Member not found.")
    # A block hides the profile: blocked members are not discoverable, matching
    # the member directory (`members.py`).
    if current_user is not None and not await can_view_member(session, current_user, user):
        raise HTTPException(status_code=404, detail="Member not found.")

    # Rank matches the leaderboard: only active members count, so a banned
    # account with leftover points cannot push everyone below it down a place.
    rank = await session.scalar(
        select(func.count(User.id)).where(User.points_balance > user.points_balance, User.is_active.is_(True))
    ) + 1
    contributions = (
        await session.scalars(select(Contribution).where(Contribution.user_id == user.id, Contribution.status == ContributionStatus.APPROVED))
    ).all()

    # Social context for the logged-in viewer.
    friendship_status = None
    message_allowed = False
    if current_user and current_user.id != user.id:
        friendship_status = await friends.status_between(session, current_user.id, user.id)
        # Independent of friendship: block, self, and privacy decide the Message button.
        message_allowed = await can_message(session, current_user, user)

    return templates.TemplateResponse(
        request,
        "public/member_profile.html",
        {
            "page_title": user.display_name,
            "member": user,
            "level": reputation.level_for_user(user),
            "rank": rank,
            "approved_contributions": contributions,
            "no_index": user.role == "user" and user.points_balance == 0,
            "friendship_status": friendship_status,
            "message_allowed": message_allowed,
        },
    )