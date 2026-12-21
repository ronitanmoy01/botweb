"""Read and write the site-wide settings an admin changes from the panel.

Each setting is a key/value row, so adding a setting needs only a new key here,
not a schema change. A setting the admin has not touched falls back to the
value in .env, so a fresh database behaves exactly as configured.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.site_settings import SiteSetting

# Keys an admin can change from the System settings page.
REGISTRATION_MODE = "registration_mode"
REQUIRE_EMAIL_VERIFICATION = "require_email_verification"
POINTS_PER_VAULT_LINK = "points_per_vault_link"
POINTS_PER_APPROVED_TITLE = "points_per_approved_title"
POINTS_PER_INVITED_MEMBER = "points_per_invited_member"
POINTS_PER_VERIFIED_REFERRAL = "points_per_verified_referral"
INVITATION_EXPIRY_HOURS = "invitation_expiry_hours"
POINTS_PER_NAME_CHANGE = "points_per_name_change"
MIN_PASSWORD_LENGTH = "min_password_length"
SITE_NAME = "site_name"
APP_BASE_URL = "app_base_url"
# SMTP: stored so the panel is the one place to configure mail. The app password is
# stored only when the admin typed one; an empty stored value means "use .env".
MAIL_ENABLED = "mail_enabled"
SMTP_HOST = "smtp_host"
SMTP_PORT = "smtp_port"
SMTP_USERNAME = "smtp_username"
SMTP_PASSWORD = "smtp_password"
SMTP_USE_SSL = "smtp_use_ssl"
MAIL_FROM_ADDRESS = "mail_from_address"
MAIL_FROM_NAME = "mail_from_name"
SUPPORT_EMAIL = "support_email"
# Rate limits: one row per policy scope ("rate_limit:<scope>") plus the fallback
# limit. The scope names and declared defaults live in app/core/ratelimit.py; a
# stored value overrides the decorator's default without a restart.
RATE_LIMIT_DEFAULT = "rate_limit_default"
RATE_LIMIT_PREFIX = "rate_limit:"

MODE_PUBLIC = "public"
MODE_INVITE_ONLY = "invite_only"


async def get_value(session: AsyncSession, key: str, default: str) -> str:
    """The admin's saved value for `key`, or `default` when none has been set."""
    return await session.scalar(select(SiteSetting.value).where(SiteSetting.key == key)) or default


async def set_value(session: AsyncSession, key: str, value: str) -> None:
    """Create or overwrite one setting. The caller commits."""
    row = await session.scalar(select(SiteSetting).where(SiteSetting.key == key))
    if row is None:
        session.add(SiteSetting(key=key, value=value))
    else:
        row.value = value


# Settings applied to the live config object, keyed by the attribute they set.
# Everything else stays env-only (paths, keys, the mail worker's internals).
_LIVE = {
    SITE_NAME: "site_name",
    APP_BASE_URL: "app_base_url",
    MIN_PASSWORD_LENGTH: "password_min_length",
    POINTS_PER_VAULT_LINK: "points_per_vault_link",
    POINTS_PER_APPROVED_TITLE: "points_per_approved_title",
    POINTS_PER_INVITED_MEMBER: "points_per_invited_member",
    POINTS_PER_VERIFIED_REFERRAL: "points_per_verified_referral",
    POINTS_PER_NAME_CHANGE: "points_per_name_change",
    INVITATION_EXPIRY_HOURS: "invitation_expiry_hours",
    MAIL_ENABLED: "mail_enabled",
    SMTP_HOST: "smtp_host",
    SMTP_PORT: "smtp_port",
    SMTP_USERNAME: "smtp_username",
    SMTP_PASSWORD: "smtp_password",
    SMTP_USE_SSL: "smtp_use_ssl",
    MAIL_FROM_ADDRESS: "mail_from_address",
    MAIL_FROM_NAME: "mail_from_name",
    SUPPORT_EMAIL: "support_email",
}
_BOOL_KEYS = {MAIL_ENABLED, SMTP_USE_SSL, REQUIRE_EMAIL_VERIFICATION}
_INT_KEYS = {
    MIN_PASSWORD_LENGTH, SMTP_PORT,
    POINTS_PER_VAULT_LINK, POINTS_PER_APPROVED_TITLE,
    POINTS_PER_INVITED_MEMBER, POINTS_PER_VERIFIED_REFERRAL,
    POINTS_PER_NAME_CHANGE, INVITATION_EXPIRY_HOURS,
}


async def stored_overrides(session: AsyncSession) -> dict[str, str]:
    """Every setting the admin has saved, as {key: value}."""
    rows = (await session.scalars(select(SiteSetting))).all()
    return {row.key: row.value for row in rows}


def apply_live(overrides: dict[str, str], settings) -> None:
    """Push stored settings onto the running config object.

    Called at startup and after a save, so a change shows up immediately in this
    process while the database row carries it across restarts and other workers.
    An empty SMTP password is skipped: blank means "keep whatever .env says".

    Rate limits are not attributes of `settings` — they are pushed onto the live
    limiter instead, so an edited budget takes effect on the next request.
    """
    for key, attr in _LIVE.items():
        raw = overrides.get(key)
        if raw is None or raw == "":
            continue
        if key in _BOOL_KEYS:
            value = raw == "true"
        elif key in _INT_KEYS:
            try:
                value = int(raw)
            except ValueError:
                continue
        else:
            value = raw
        setattr(settings, attr, value)

    from app.core import ratelimit

    policies = {
        key[len(RATE_LIMIT_PREFIX):]: raw
        for key, raw in overrides.items()
        if key.startswith(RATE_LIMIT_PREFIX) and raw
    }
    if policies:
        ratelimit.set_policies(policies)
    if RATE_LIMIT_DEFAULT in overrides:
        ratelimit.set_default_limit(overrides[RATE_LIMIT_DEFAULT])


async def apply_stored(session: AsyncSession, settings) -> None:
    """Load the saved settings and apply the live ones to `settings`."""
    apply_live(await stored_overrides(session), settings)