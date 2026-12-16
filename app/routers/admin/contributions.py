"""Admin: review member contributions and reward approved ones with points.

Approval is the point of the system: a contribution only becomes reputation
when a human has looked at it, and the reward is granted exactly once via the
points ledger's idempotency key so a retried approve cannot double-credit.
"""

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session
from app.core.templating import templates
from app.dependencies.auth import check_csrf, get_csrf_token, require_roles
from app.models.catalog import Movie, MovieStatus, Series
from app.models.community import Contribution, ContributionStatus, PointsReason
from app.models.user import Role, User
from app.models.vault import VaultLink, VaultStatus
from app.services import points, site_settings, vault
from app.services.admin_log import log_action

router = APIRouter(include_in_schema=False, prefix="/admin-panel/contributions")
_URL = "/admin-panel/contributions/"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _publish_title(session: AsyncSession, contribution: Contribution, admin: User) -> None:
    """Publish the movie/series this contribution created and approve its links.

    The payload exists only for rows the /contribute/ flow created (hand-written
    contributions have none), and the title stays a draft until a human approves.
    """
    try:
        payload = json.loads(contribution.payload or "{}")
        movie_id, series_id = payload.get("movie_id"), payload.get("series_id")
        if movie_id:
            item = await session.get(Movie, uuid.UUID(movie_id))
        elif series_id:
            item = await session.get(Series, uuid.UUID(series_id))
        else:
            return
    except (ValueError, TypeError, AttributeError):
        # Legacy or hand-written rows have no usable payload; nothing to publish.
        return
    if item is None:
        return

    if item.status == MovieStatus.DRAFT:
        item.status = MovieStatus.PUBLISHED
        item.published_at = _now()

    # The links came in with the title, so approving the title approves them too;
    # otherwise the page stays behind the vault gate with nothing to reveal.
    column = VaultLink.series_id if series_id else VaultLink.movie_id
    pending = (
        await session.scalars(select(VaultLink).where(column == item.id, VaultLink.status == VaultStatus.PENDING))
    ).all()
    if not pending:
        return
    reward = int(
        await site_settings.get_value(
            session, site_settings.POINTS_PER_VAULT_LINK, str(get_settings().points_per_vault_link)
        )
    )
    for link in pending:
        await vault.approve_link(session, admin, link, reward)


async def _review_row(session: AsyncSession, contribution: Contribution) -> dict:
    """Resolve a contribution into everything an admin needs to verify it.

    Hand-written rows have no payload, so kind/title/links stay None and the
    template falls back to the title text.
    """
    kind = title = None
    links: list[VaultLink] = []
    try:
        payload = json.loads(contribution.payload or "{}")
    except (ValueError, TypeError):
        payload = {}
    if isinstance(payload, dict):
        if payload.get("kind") in ("movie", "series"):
            kind = payload["kind"]
        try:
            if payload.get("movie_id"):
                kind = kind or "movie"
                title = await session.get(Movie, uuid.UUID(str(payload["movie_id"])))
            elif payload.get("series_id"):
                kind = kind or "series"
                title = await session.get(Series, uuid.UUID(str(payload["series_id"])))
        except (ValueError, TypeError):
            title = None
    if title is not None:
        column = VaultLink.series_id if isinstance(title, Series) else VaultLink.movie_id
        links = list(
            await session.scalars(
                select(VaultLink).where(column == title.id).order_by(VaultLink.created_at.asc())
            )
        )
    author = await session.get(User, contribution.user_id)
    return {"c": contribution, "kind": kind, "title": title, "links": links, "author": author}


@router.get("/", response_class=HTMLResponse)
async def contributions_list(
    request: Request, admin: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN, Role.EDITOR)), session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    pending = (
        await session.scalars(select(Contribution).where(Contribution.status == ContributionStatus.PENDING).order_by(Contribution.created_at.asc()))
    ).all()
    reviewed = (
        await session.scalars(
            select(Contribution).where(Contribution.status != ContributionStatus.PENDING).order_by(Contribution.created_at.desc()).limit(50)
        )
    ).all()
    pending_rows = [await _review_row(session, c) for c in pending]
    return templates.TemplateResponse(
        request,
        "admin/contributions.html",
        {
            "page_title": "Contributions",
            "actor": admin,
            "csrf_token": get_csrf_token(request),
            "pending": pending_rows,
            "reviewed": reviewed,
            "flash_message": request.session.pop("flash_message", None),
        },
    )


@router.post("/{contribution_id}/approve/", response_model=None)
async def approve_contribution(
    request: Request,
    contribution_id: uuid.UUID,
    csrf_token: str = Form(""),
    admin: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN, Role.EDITOR)),
    session: AsyncSession = Depends(get_session),
):
    check_csrf(request, csrf_token)
    contribution = await session.get(Contribution, contribution_id)
    if contribution is None or contribution.status != ContributionStatus.PENDING:
        request.session["flash_message"] = "That contribution is no longer pending."
        return RedirectResponse(_URL, status_code=303)

    reward = int(
        await site_settings.get_value(
            session, site_settings.POINTS_PER_APPROVED_TITLE,
            str(get_settings().points_per_approved_title),
        )
    )
    author = await session.get(User, contribution.user_id)
    credited = False
    if author is not None and reward > 0:
        await points.credit(
            session, author, reward, PointsReason.CONTRIBUTION_REWARD,
            f"contribution:reward:{contribution.id}",
            reference_type="contribution", reference_id=contribution.id,
        )
        credited = True

    contribution.status = ContributionStatus.APPROVED
    contribution.reviewed_by = admin.id
    contribution.reviewed_at = _now()
    contribution.points_reward = reward if credited else 0

    # Approving a member's submission is what publishes it; nothing else does.
    await _publish_title(session, contribution, admin)

    log_action(session, admin, "contribution.approved", target=contribution.title[:255], detail=f"+{reward} pts" if credited else "no reward")
    await session.commit()
    request.session["flash_message"] = f"Approved “{contribution.title}”" + (f" — {reward} points awarded." if credited else ".")
    return RedirectResponse(_URL, status_code=303)


@router.post("/{contribution_id}/reject/", response_model=None)
async def reject_contribution(
    request: Request,
    contribution_id: uuid.UUID,
    note: str = Form(""),
    csrf_token: str = Form(""),
    admin: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN, Role.EDITOR)),
    session: AsyncSession = Depends(get_session),
):
    check_csrf(request, csrf_token)
    contribution = await session.get(Contribution, contribution_id)
    if contribution is None or contribution.status != ContributionStatus.PENDING:
        request.session["flash_message"] = "That contribution is no longer pending."
        return RedirectResponse(_URL, status_code=303)

    contribution.status = ContributionStatus.REJECTED
    contribution.reviewed_by = admin.id
    contribution.review_note = note.strip()[:500]
    contribution.reviewed_at = _now()

    # A rejected submission must not leave its draft title behind: it would stay
    # unpublished and keep its IMDb id blocked from ever being submitted again.
    try:
        payload = json.loads(contribution.payload or "{}")
        await vault.discard_draft(
            session,
            movie_id=payload.get("movie_id") or None,
            series_id=payload.get("series_id") or None,
        )
    except (ValueError, TypeError, AttributeError):
        pass

    log_action(session, admin, "contribution.rejected", target=contribution.title[:255], detail=contribution.review_note)
    await session.commit()
    request.session["flash_message"] = f"Rejected “{contribution.title}”."
    return RedirectResponse(_URL, status_code=303)