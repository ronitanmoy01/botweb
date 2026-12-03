"""Member: points history showing all adds and deductions."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.templating import templates
from app.dependencies.auth import get_current_user
from app.models.community import PointsLedger
from app.models.user import User

router = APIRouter(include_in_schema=False)


@router.get("/points/", response_class=HTMLResponse)
async def points_history(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    ledger = (
        await session.scalars(
            select(PointsLedger)
            .where(PointsLedger.user_id == user.id)
            .order_by(PointsLedger.created_at.desc())
            .limit(100)
        )
    ).all()
    return templates.TemplateResponse(
        request,
        "member/points.html",
        {
            "page_title": "Points History",
            "actor": user,
            "ledger": ledger,
        },
    )
