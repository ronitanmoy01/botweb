"""Build and deployment facts for the super-admin System Information page.

The image is built without `.git` (see .dockerignore), so the commit is baked in at
build time through environment variables. Reading `.git` directly is the local
fallback, and "unknown" is the honest answer when neither exists.
"""

import os
import platform
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import BASE_DIR, get_settings

_UNKNOWN = "unknown"
_GITHUB = "https://github.com/ronitanmoy01/botweb"


def _git_value(*path: str) -> str | None:
    """Read one ref out of a plain .git directory, or None when there is none."""
    try:
        return (BASE_DIR.joinpath(".git", *path)).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _commit() -> str:
    baked = os.environ.get("GIT_COMMIT", "").strip()
    if baked:
        return baked
    head = _git_value("HEAD")
    if not head:
        return _UNKNOWN
    # HEAD is either the sha itself (detached) or "ref: refs/heads/main".
    if head.startswith("ref: "):
        return _git_value(*head[5:].split("/")) or _UNKNOWN
    return head


def _branch() -> str:
    baked = os.environ.get("GIT_BRANCH", "").strip()
    if baked:
        return baked
    head = _git_value("HEAD") or ""
    return head[5:].removeprefix("refs/heads/") if head.startswith("ref: ") else "(detached)"


def _version() -> str:
    baked = os.environ.get("APP_VERSION", "").strip()
    if baked:
        return baked
    try:
        with (BASE_DIR / "pyproject.toml").open("rb") as handle:
            return str(tomllib.load(handle)["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return _UNKNOWN


def _database() -> str:
    url = get_settings().database_url
    if url.startswith("postgresql"):
        return "PostgreSQL"
    if url.startswith("sqlite"):
        return "SQLite"
    return url.split(":", 1)[0] or _UNKNOWN


def build_info() -> dict:
    """Everything the System Information page renders."""
    settings = get_settings()
    commit = _commit()
    return {
        "app_name": settings.site_name,
        "version": _version(),
        "commit": commit,
        "short_commit": commit[:7] if commit != _UNKNOWN else _UNKNOWN,
        "branch": _branch(),
        "build_date": os.environ.get("BUILD_DATE", "").strip() or _UNKNOWN,
        "environment": settings.environment,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "platform": platform.platform(),
        "framework": "FastAPI",
        "database": _database(),
        "server_time": datetime.now(timezone.utc).replace(tzinfo=None),
        "github_url": _GITHUB,
        "year": datetime.now(timezone.utc).year,
    }
