"""Admin moderation: message and user reports review (restricted, audited access)."""

import uuid

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.templating import templates
from app.dependencies.auth import check_csrf, require_roles
from app.models.messaging import Message
from app.models.user import Role, User
from app.services import reports

router = APIRouter(include_in_schema=False)


@router.get("/admin-panel/social/reports/", response_class=HTMLResponse)
async def reports_list(
    request: Request,
    user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    session: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Pending message and user reports. Access to reported content is explicit and audited."""
    pending_messages = await reports.list_pending(session)
    message_reports = []
    for report in pending_messages:
        message = await session.get(Message, report.message_id)
        reporter = await session.get(User, report.reporter_id)
        if message and reporter:
            message_reports.append({"report": report, "message": message, "reporter": reporter})

    pending_users = await reports.list_pending_user_reports(session)
    user_reports = []
    for report in pending_users:
        reported = await session.get(User, report.reported_user_id)
        reporter = await session.get(User, report.reporter_id)
        if reported and reporter:
            user_reports.append({"report": report, "reported": reported, "reporter": reporter})

    return templates.TemplateResponse(
        request, "admin/social_reports.html", {
            "page_title": "Social Reports",
            "message_reports": message_reports,
            "user_reports": user_reports
        }
    )


@router.post("/admin-panel/social/reports/review/", response_model=None)
async def review_message_report(
    request: Request,
    report_id: str = Form(...),
    action: str = Form(""),
    note: str = Form(""),
    csrf_token: str = Form(...),
    user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    resolve = action == "resolve"
    ok, msg = await reports.review(session, user, uuid.UUID(report_id), resolve, note)
    request.session["flash_message"] = msg
    return RedirectResponse("/admin-panel/social/reports/", status_code=303)


@router.post("/admin-panel/social/user-reports/review/", response_model=None)
async def review_user_report(
    request: Request,
    report_id: str = Form(...),
    action: str = Form(""),
    note: str = Form(""),
    csrf_token: str = Form(...),
    user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    check_csrf(request, csrf_token)
    resolve = action == "resolve"
    ok, msg = await reports.review_user_report(session, user, uuid.UUID(report_id), resolve, note)
    request.session["flash_message"] = msg
    return RedirectResponse("/admin-panel/social/reports/", status_code=303)
