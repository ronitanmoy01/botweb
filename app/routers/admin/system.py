"""Admin: build and deployment facts, for super admins only."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.core.templating import templates
from app.dependencies.auth import require_roles
from app.models.user import Role, User
from app.services.system_info import build_info, remote_commit_info

router = APIRouter(include_in_schema=False, prefix="/admin-panel/system")


@router.get("/", response_class=HTMLResponse)
async def system_information(
    request: Request, admin: User = Depends(require_roles(Role.SUPER_ADMIN))
) -> HTMLResponse:
    info = build_info()
    info["remote"] = await remote_commit_info(info["branch"])
    return templates.TemplateResponse(
        request,
        "admin/system_info.html",
        {"page_title": "System information", "actor": admin, "info": info},
    )
