"""Build and deployment facts for the super-admin System Information page.

The image is built without `.git` (see .dockerignore), so the commit is baked in at
build time through environment variables. Reading `.git` directly is the local
fallback, and "unknown" is the honest answer when neither exists.
"""

import json
import os
import platform
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import BASE_DIR, get_settings

_UNKNOWN = "unknown"
_GITHUB = "https://github.com/ronitanmoy01/botweb"
# Written by the Dockerfile at build time, before .git is removed from the image.
_BUILD_FILE = BASE_DIR / "build_info.json"


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _git_value(*path: str) -> str | None:
    """Read one ref out of a plain .git directory, or None when there is none."""
    return _read(BASE_DIR.joinpath(".git", *path))


def _git_ref(ref: str) -> str | None:
    """Resolve a ref, falling back to packed-refs (clones and GC pack them)."""
    value = _git_value(*ref.split("/"))
    if value:
        return value
    packed = _git_value("packed-refs") or ""
    for line in packed.splitlines():
        sha, _, name = line.partition(" ")
        if name.strip() == ref and not sha.startswith(("#", "^")):
            return sha
    return None


def _git_commit() -> str | None:
    head = _git_value("HEAD")
    if not head:
        return None
    # HEAD is either the sha itself (detached checkout) or "ref: refs/heads/main".
    if head.startswith("ref: "):
        return _git_ref(head[5:].strip())
    return head


def _git_branch() -> str | None:
    head = _git_value("HEAD") or ""
    if head.startswith("ref: "):
        return head[5:].strip().removeprefix("refs/heads/")
    return None


def _baked() -> dict:
    raw = _read(_BUILD_FILE)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _env(name: str) -> str:
    """Env value, treating the Dockerfile's ``unknown`` placeholder as unset."""
    value = os.environ.get(name, "").strip()
    return "" if value == _UNKNOWN else value


def _commit() -> str:
    return (
        _env("GIT_COMMIT")
        or str(_baked().get("commit") or "").strip()
        or _git_commit()
        or _UNKNOWN
    )


def _branch() -> str:
    return (
        _env("GIT_BRANCH")
        or str(_baked().get("branch") or "").strip()
        or _git_branch()
        or _UNKNOWN
    )


def write_build_info() -> dict:
    """Freeze the build's git facts into build_info.json before .git is stripped.

    Build platforms often drop .git from the build context, so the Dockerfile
    passes GIT_COMMIT/GIT_BRANCH as build args; those win over .git.
    """
    commit = _env("GIT_COMMIT") or _git_commit() or _UNKNOWN
    branch = _env("GIT_BRANCH") or _git_branch() or _UNKNOWN
    data = {
        "commit": commit,
        "branch": branch,
        "built_at": _env("BUILD_DATE") or datetime.now(timezone.utc).strftime("%b %d, %Y %H:%M UTC"),
    }
    _BUILD_FILE.write_text(json.dumps(data), encoding="utf-8")
    return data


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
        "build_date": os.environ.get("BUILD_DATE", "").strip() or str(_baked().get("built_at") or "").strip() or _UNKNOWN,
        "environment": settings.environment,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "platform": platform.platform(),
        "framework": "FastAPI",
        "database": _database(),
        "server_time": datetime.now(timezone.utc).replace(tzinfo=None),
        "github_url": _GITHUB,
        "year": datetime.now(timezone.utc).year,
    }
