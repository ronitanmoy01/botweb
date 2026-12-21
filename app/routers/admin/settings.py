"""Admin: one System settings page for every runtime-editable value.

Site behaviour and SMTP both live here, persisted in ``site_settings`` so a
change survives restarts and reaches every worker. Values are read on each
request (or pushed onto the live config on save), never baked into a template.
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import ratelimit
from app.core.config import get_settings
from app.core.database import get_session
from app.core.templating import templates
from app.dependencies.auth import check_csrf, get_csrf_token, require_roles
from app.models.email import EmailOutbox, EmailStatus
from app.models.user import Role, User
from app.services import site_settings
from app.services.email import render_email, send_message

router = APIRouter(include_in_schema=False, prefix="/admin-panel/settings")
_URL = "/admin-panel/settings/"


async def _value(session: AsyncSession, key: str, default) -> str:
    """Stored value, falling back to the config default (stringified)."""
    return await site_settings.get_value(session, key, str(default))


@router.get("/", response_class=HTMLResponse)
async def site_settings_page(
    request: Request,
    admin: User = Depends(require_roles(Role.SUPER_ADMIN)),
    session: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    d = get_settings()
    overrides = await site_settings.stored_overrides(session)
    queued = await session.scalar(select(func.count(EmailOutbox.id)).where(EmailOutbox.status == EmailStatus.PENDING))
    failed = await session.scalar(select(func.count(EmailOutbox.id)).where(EmailOutbox.status == EmailStatus.FAILED))

    def stored(key: str, default) -> str:
        # An unset key shows the live default so the form is never blank.
        return overrides.get(key) or str(default)

    # Every rate-limit policy, grouped for the form. Each input is named
    # "rl_<scope>" and shows the stored value or the decorator's default.
    rate_limit_groups = [
        (heading, [(scope, label, overrides.get(f"{site_settings.RATE_LIMIT_PREFIX}{scope}") or ratelimit.policy_value(scope))
                   for scope, label in entries])
        for heading, entries in ratelimit.POLICY_GROUPS
    ]

    return templates.TemplateResponse(
        request,
        "admin/settings.html",
        {
            "page_title": "System settings",
            "actor": admin,
            "csrf_token": get_csrf_token(request),
            "flash_message": request.session.pop("flash_message", None),
            # Site
            "site_name": stored(site_settings.SITE_NAME, d.site_name),
            "app_base_url": stored(site_settings.APP_BASE_URL, d.app_base_url),
            "registration_mode": stored(site_settings.REGISTRATION_MODE, d.registration_mode),
            "require_verification": stored(site_settings.REQUIRE_EMAIL_VERIFICATION, "true" if d.require_email_verification else "false") == "true",
            "min_password_length": stored(site_settings.MIN_PASSWORD_LENGTH, d.password_min_length),
            # Points
            "points_per_vault_link": stored(site_settings.POINTS_PER_VAULT_LINK, d.points_per_vault_link),
            "points_per_approved_title": stored(site_settings.POINTS_PER_APPROVED_TITLE, d.points_per_approved_title),
            "points_per_invited_member": stored(site_settings.POINTS_PER_INVITED_MEMBER, d.points_per_invited_member),
            "points_per_verified_referral": stored(site_settings.POINTS_PER_VERIFIED_REFERRAL, d.points_per_verified_referral),
            "points_per_name_change": stored(site_settings.POINTS_PER_NAME_CHANGE, d.points_per_name_change),
            "invitation_expiry_hours": stored(site_settings.INVITATION_EXPIRY_HOURS, d.invitation_expiry_hours),
            # Email
            "mail_enabled": stored(site_settings.MAIL_ENABLED, "true" if d.mail_enabled else "false") == "true",
            "smtp_host": stored(site_settings.SMTP_HOST, d.smtp_host),
            "smtp_port": stored(site_settings.SMTP_PORT, d.smtp_port),
            "smtp_username": stored(site_settings.SMTP_USERNAME, d.smtp_username),
            "smtp_use_ssl": stored(site_settings.SMTP_USE_SSL, "true" if d.smtp_use_ssl else "false") == "true",
            "mail_from_address": stored(site_settings.MAIL_FROM_ADDRESS, d.mail_from_address),
            "mail_from_name": stored(site_settings.MAIL_FROM_NAME, d.mail_from_name),
            "support_email": stored(site_settings.SUPPORT_EMAIL, d.support_email),
            # Rate limiting
            "rate_limit_default": overrides.get(site_settings.RATE_LIMIT_DEFAULT, ratelimit.default_limit()),
            "rate_limit_enabled": d.rate_limit_enabled,
            "rate_limit_groups": rate_limit_groups,
            "email_configured": d.email_configured,
            "smtp_password_set": bool(overrides.get(site_settings.SMTP_PASSWORD) or d.smtp_password),
            "queued": queued or 0,
            "failed": failed or 0,
        },
    )


# (key, parser) for every value the form writes. Kept beside the save handler so a
# new setting is one tuple, not another block of copy-paste.
def _clamp(value: int, low: int, high: int) -> str:
    return str(max(low, min(value, high)))


@router.post("/save/", response_model=None)
async def save_settings(
    request: Request,
    site_name: str = Form(""),
    app_base_url: str = Form(""),
    registration_mode: str = Form("invite_only"),
    require_verification: bool = Form(False),
    min_password_length: int = Form(12),
    points_per_vault_link: int = Form(25),
    points_per_approved_title: int = Form(50),
    points_per_invited_member: int = Form(1000),
    points_per_verified_referral: int = Form(0),
    points_per_name_change: int = Form(0),
    invitation_expiry_hours: int = Form(72),
    mail_enabled: bool = Form(False),
    smtp_host: str = Form(""),
    smtp_port: int = Form(587),
    smtp_username: str = Form(""),
    smtp_password: str = Form(""),
    smtp_use_ssl: bool = Form(False),
    mail_from_address: str = Form(""),
    mail_from_name: str = Form(""),
    support_email: str = Form(""),
    csrf_token: str = Form(""),
    admin: User = Depends(require_roles(Role.SUPER_ADMIN)),
    session: AsyncSession = Depends(get_session),
):
    """Persist every setting, then push the live ones onto the running config."""
    check_csrf(request, csrf_token)
    ss = site_settings

    writes = {
        ss.SITE_NAME: site_name.strip() or get_settings().site_name,
        ss.APP_BASE_URL: app_base_url.strip().rstrip("/"),
        ss.REGISTRATION_MODE: registration_mode if registration_mode in ("public", "invite_only") else "invite_only",
        ss.REQUIRE_EMAIL_VERIFICATION: "true" if require_verification else "false",
        ss.MIN_PASSWORD_LENGTH: _clamp(min_password_length, 6, 128),
        ss.POINTS_PER_VAULT_LINK: _clamp(points_per_vault_link, 0, 10000),
        ss.POINTS_PER_APPROVED_TITLE: _clamp(points_per_approved_title, 0, 10000),
        ss.POINTS_PER_INVITED_MEMBER: _clamp(points_per_invited_member, 0, 1000000),
        ss.POINTS_PER_VERIFIED_REFERRAL: _clamp(points_per_verified_referral, 0, 1000000),
        ss.POINTS_PER_NAME_CHANGE: _clamp(points_per_name_change, 0, 1000000),
        ss.INVITATION_EXPIRY_HOURS: _clamp(invitation_expiry_hours, 1, 8760),
        ss.MAIL_ENABLED: "true" if mail_enabled else "false",
        ss.SMTP_HOST: smtp_host.strip(),
        ss.SMTP_PORT: _clamp(smtp_port, 1, 65535),
        ss.SMTP_USERNAME: smtp_username.strip(),
        ss.SMTP_USE_SSL: "true" if smtp_use_ssl else "false",
        ss.MAIL_FROM_ADDRESS: mail_from_address.strip(),
        ss.MAIL_FROM_NAME: mail_from_name.strip(),
        ss.SUPPORT_EMAIL: support_email.strip(),
    }
    for key, value in writes.items():
        await ss.set_value(session, key, value)
    # The app password is write-only: store it only when one was typed, so a save
    # with the field blank keeps the existing secret.
    if smtp_password.strip():
        await ss.set_value(session, ss.SMTP_PASSWORD, smtp_password.strip())

    # Rate limits: one dynamic field per policy ("rl_<scope>") plus the fallback
    # limit. Missing fields are left alone so a partial post never wipes a policy.
    form = await request.form()
    invalid: list[str] = []
    defaults = ratelimit.policy_defaults()
    rl_writes: dict[str, str] = {}
    for _heading, entries in ratelimit.POLICY_GROUPS:
        for scope, label in entries:
            raw = form.get(f"rl_{scope}")
            if raw is None:
                continue
            value = str(raw).strip() or defaults.get(scope, "")
            if not ratelimit.is_valid(value):
                invalid.append(label)
                continue
            rl_writes[f"{ss.RATE_LIMIT_PREFIX}{scope}"] = value
    rl_default = form.get("rate_limit_default")
    if rl_default is not None:
        value = str(rl_default).strip()
        if value == "" or ratelimit.is_valid(value):
            rl_writes[ss.RATE_LIMIT_DEFAULT] = value
        else:
            invalid.append("General default limit")
    for key, value in rl_writes.items():
        await ss.set_value(session, key, value)

    await session.commit()

    # Make the change live in this process too (DB carries it across restarts/workers).
    ss.apply_live({k: v for k, v in writes.items()}, get_settings())
    ss.apply_live(rl_writes, get_settings())
    if smtp_password.strip():
        get_settings().smtp_password = smtp_password.strip()
    # The site name is a template global read once at import; refresh it so a
    # rename shows on the next page instead of after a restart.
    templates.env.globals["site_name"] = get_settings().site_name
    # A changed base URL must reach the email templates, which read it per send.
    request.session["flash_message"] = (
        f"Settings saved. Ignored invalid rate limit value(s): {', '.join(invalid)}."
        if invalid else "Settings saved."
    )
    return RedirectResponse(_URL, status_code=303)


@router.post("/test-email/", response_model=None)
async def send_test(
    request: Request,
    recipient: str = Form(""),
    csrf_token: str = Form(""),
    admin: User = Depends(require_roles(Role.SUPER_ADMIN)),
):
    """Send a real test email using the saved settings."""
    check_csrf(request, csrf_token)
    settings = get_settings()
    recipient = recipient.strip().lower()
    html, text = render_email(
        "test_email",
        {"display_name": admin.display_name or "there", "from_address": settings.mail_from_address},
    )
    try:
        await send_message(recipient, f"{settings.site_name} — email test", html, text)
    except Exception as exc:  # noqa: BLE001 - surface the failure, don't kill the panel
        request.session["flash_message"] = f"Test email failed: {type(exc).__name__}: {exc}"
        return RedirectResponse(_URL, status_code=303)
    request.session["flash_message"] = f"Test email sent to {recipient}."
    return RedirectResponse(_URL, status_code=303)
