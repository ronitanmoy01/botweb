from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]
# Bundled resources (templates, static, migrations, alembic.ini) live inside the app package so the wheel carries them.
APP_DIR = Path(__file__).resolve().parents[1]
DEV_SECRET_KEY = "dev-only-insecure-change-me"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128  # caps the work a single request can force on the password hasher


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="MOVIEHUB_", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    secret_key: str = DEV_SECRET_KEY
    # SQLite is the local fallback; set MOVIEHUB_DATABASE_URL to postgresql+asyncpg://... for PostgreSQL.
    database_url: str = f"sqlite+aiosqlite:///{(BASE_DIR / 'moviehub.db').as_posix()}"
    site_name: str = "MovieHub"

    # ---- Passwords ----
    # Minimum length enforced on registration and password change.
    password_min_length: int = MIN_PASSWORD_LENGTH
    # Maximum length, capping the work a single request can force on the hasher.
    password_max_length: int = MAX_PASSWORD_LENGTH

    # ---- Email / Gmail SMTP ----
    mail_enabled: bool = False
    mail_from_name: str = "MovieHub"
    mail_from_address: str = ""
    support_email: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    smtp_timeout: int = 20
    # IANA timezone used to render timestamps in the UI (e.g. Asia/Dhaka).
    timezone: str = "UTC"
    # Who may join: "invite_only" requires an invitation, "public" opens sign-up to anyone.
    registration_mode: Literal["invite_only", "public"] = "invite_only"
    # New accounts must confirm their email by clicking the link we send them.
    require_email_verification: bool = True
    # Public base URL used to build absolute links in emails. Never read from the request Host header.
    app_base_url: str = "http://localhost:8000"
    password_reset_token_expire_minutes: int = 30
    email_verification_token_expire_hours: int = 24
    email_max_retries: int = 3
    email_worker_interval_seconds: int = 10

    # ---- Cloudflare Turnstile ----
    # Public site key (rendered into forms); secret key is server-only and enables verification when set.
    turnstile_site_key: str = ""
    turnstile_secret_key: str = ""
    # Exact hostname Cloudflare must report (e.g. moviehub.of.to). Used as-is, no URL parsing.
    # Leave blank to derive it from APP_BASE_URL instead.
    turnstile_hostname: str = ""

    # ---- Points / community ----
    # Points the inviter pays to send an invitation.
    points_per_invited_member: int = 1000
    invitation_expiry_hours: int = 72
    # Points per approved vault link (file/stream links only; IMDb links pay nothing).
    points_per_vault_link: int = 25
    # Points for a submitted movie/series when it is approved and published.
    points_per_approved_title: int = 50
    # Points the inviter earns once an invitee verifies their email. 0 = no bonus.
    points_per_verified_referral: int = 0
    # Points charged to change a display name. 0 keeps it free (the default).
    points_per_name_change: int = 0
    # Resend-verification cooldown, in seconds.
    resend_verification_cooldown_seconds: int = 60

    # ---- Rate limiting (slowapi) ----
    # Master switch: when false, no request is rate limited (used in tests and for
    # quick rollback). Never disable in production without a reason.
    rate_limit_enabled: bool = True
    # Fallback applied to every request not covered by an explicit endpoint limit.
    rate_limit_default: str = "120/minute"
    # slowapi/limits storage backend. memory:// is process-local and resets on
    # restart; point this at a shared redis:// URL for multi-instance deploys.
    rate_limit_storage_uri: str = "memory://"
    # Comma-separated list of proxy IPs (e.g. the Northflank load balancer) whose
    # X-Forwarded-For / X-Real-IP headers are trusted. Everything else falls back
    # to the socket peer address, so clients can't spoof their identity.
    rate_limit_trusted_proxies: str = ""
    # slowapi strategy: fixed-window (default) or moving-window.
    rate_limit_strategy: str = "fixed-window"

    @property
    def local_zone(self):
        """ZoneInfo for the site's display timezone; falls back to UTC if invalid."""
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            return ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            from datetime import timezone as _tz

            return _tz.utc

    @property
    def email_configured(self) -> bool:
        """True when email can actually be sent (enabled, and host + auth + from address are set)."""
        return bool(self.mail_enabled and self.smtp_host and self.smtp_username and self.mail_from_address)

    @model_validator(mode="after")
    def _require_real_secret_in_production(self) -> "Settings":
        # Block hardcoded dev secret in all environments except 'test' (where test fixtures may rely on it)
        if self.environment != "test" and self.secret_key == DEV_SECRET_KEY:
            raise ValueError(
                f"MOVIEHUB_SECRET_KEY must be set when MOVIEHUB_ENVIRONMENT={self.environment}. "
                "Generate one with: uv run python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        # The Help page support address falls back to the mail-from address so a
        # site needs only one configured mailbox.
        if not self.support_email:
            self.support_email = self.mail_from_address
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
