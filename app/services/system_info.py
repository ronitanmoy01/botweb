"""Build and deployment facts for the super-admin System Information page.

Commit facts come from the first source that has them: environment variables,
the file the Dockerfile bakes at build time, or a `.git` directory. A build
platform may provide none of the three (it strips `.git` and passes no build
args), so `remote_commit_info` can also read the deployed branch from the
public GitHub repository at runtime.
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
_REMOTE_TTL_SECONDS = 900
_remote_cache: dict[str, tuple[float, dict]] = {}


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


def _github_head(branch: str) -> str | None:
    """Branch head sha from GitHub, resolved during `docker build`.

    Northflank hands the builder a file snapshot with no .git, so this is how the
    image learns its own commit without any platform build settings. Best-effort:
    a failed lookup leaves the commit unknown instead of failing the build.
    """
    import httpx

    try:
        response = httpx.get(
            f"{_GITHUB.replace('github.com', 'api.github.com/repos')}/commits/{branch}", timeout=10.0
        )
        if response.status_code != 200:
            return None
        return str(response.json().get("sha") or "") or None
    except Exception:  # noqa: BLE001 - never fail an image build over a lookup
        return None


def write_build_info() -> dict:
    """Freeze what this image was built from into build_info.json.

    Called by the Dockerfile before .git is deleted. Sources, in order: build env,
    the build context's .git, then the GitHub head of the branch (the commit a
    snapshot build was taken from).
    """
    branch = _env("GIT_BRANCH") or _git_branch() or "main"
    data = {
        "commit": _env("GIT_COMMIT") or _git_commit() or _github_head(branch) or _UNKNOWN,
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


async def remote_commit_info(branch: str) -> dict:
    """Latest commit on the deployed branch, read from the public GitHub repo.

    A build platform can strip `.git` and pass no build args, leaving the image
    with no commit of its own. The branch head is the closest honest answer then,
    and it is labelled as such. Cached in-process; failures return {} so the page
    still renders.
    """
    branch = branch if branch and branch != _UNKNOWN else "main"
    now = datetime.now(timezone.utc).timestamp()
    cached = _remote_cache.get(branch)
    if cached and now - cached[0] < _REMOTE_TTL_SECONDS:
        return cached[1]

    import httpx

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(
                f"{_GITHUB.replace('github.com', 'api.github.com/repos')}/commits/{branch}"
            )
        if response.status_code != 200:
            return {}
        data = response.json()
        info = {
            "sha": str(data.get("sha") or ""),
            "branch": branch,
            "date": str((data.get("commit") or {}).get("committer", {}).get("date") or ""),
            "message": str((data.get("commit") or {}).get("message") or "").splitlines()[0][:100],
        }
    except Exception:  # noqa: BLE001 - a network hiccup must not break an admin page
        return {}
    if not info["sha"]:
        return {}
    _remote_cache[branch] = (now, info)
    return info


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
        "build_date": _env("BUILD_DATE") or str(_baked().get("built_at") or "").strip() or _UNKNOWN,
        "environment": settings.environment,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "platform": platform.platform(),
        "framework": "FastAPI",
        "database": _database(),
        "server_time": datetime.now(timezone.utc).replace(tzinfo=None),
        "github_url": _GITHUB,
        "year": datetime.now(timezone.utc).year,
    }
