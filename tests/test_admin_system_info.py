"""System information page: super-admin only, and it must report real build facts."""

import asyncio
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.main import app
from app.models.user import Role, User


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _seed(email: str, role: Role) -> uuid.UUID:
    async def run() -> uuid.UUID:
        async with SessionLocal() as session:
            user = User(email=email, password_hash=hash_password("password1234"), display_name="T", role=role, is_active=True)
            session.add(user)
            await session.commit()
            return user.id

    return asyncio.run(run())


def _login(client: TestClient, email: str) -> None:
    page = client.get("/login/")
    client.post("/login/", data={"email": email, "password": "password1234", "csrf_token": _csrf(page.text)})


def test_super_admin_sees_system_information(client):
    _seed("syssuper@example.com", Role.SUPER_ADMIN)
    _login(client, "syssuper@example.com")

    html = client.get("/admin-panel/system/").text
    assert "System Information" in html
    assert "Git Commit" in html
    assert "FastAPI" in html
    assert "Python" in html
    assert "ronitanmoy01/botweb" in html


def test_plain_admin_is_denied(client):
    _seed("sysadmin@example.com", Role.ADMIN)
    _login(client, "sysadmin@example.com")
    assert client.get("/admin-panel/system/").status_code == 403


def test_anonymous_cannot_reach_it(client):
    assert client.get("/admin-panel/system/", follow_redirects=False).status_code in (401, 303, 307)


def test_sidebar_only_links_it_for_super_admins(client):
    _seed("sideadmin@example.com", Role.ADMIN)
    _login(client, "sideadmin@example.com")
    assert "/admin-panel/system/" not in client.get("/admin-panel/").text

    _seed("sidesuper@example.com", Role.SUPER_ADMIN)
    _login(client, "sidesuper@example.com")
    assert "/admin-panel/system/" in client.get("/admin-panel/").text


def test_build_info_reports_the_repository_version():
    from app.services.system_info import build_info

    info = build_info()
    assert info["version"] and info["version"] != "unknown"
    assert info["framework"] == "FastAPI"
    assert info["database"] in ("PostgreSQL", "SQLite")
    assert len(info["short_commit"]) in (7, len("unknown"))


def test_build_info_reads_baked_file_when_git_is_gone(tmp_path, monkeypatch):
    """The Docker image has no .git; write_build_info freezes the commit at build time."""
    from app.services import system_info

    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (tmp_path / ".git" / "refs" / "heads").mkdir(parents=True)
    sha = "a" * 40
    (tmp_path / ".git" / "refs" / "heads" / "main").write_text(sha + "\n", encoding="utf-8")

    monkeypatch.setattr(system_info, "BASE_DIR", tmp_path)
    monkeypatch.setattr(system_info, "_BUILD_FILE", tmp_path / "build_info.json")
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    monkeypatch.delenv("GIT_BRANCH", raising=False)
    monkeypatch.delenv("BUILD_DATE", raising=False)

    assert system_info._commit() == sha
    assert system_info._branch() == "main"

    baked = system_info.write_build_info()
    assert baked["commit"] == sha and baked["branch"] == "main"

    import shutil

    shutil.rmtree(tmp_path / ".git")
    info = system_info.build_info()
    assert info["commit"] == sha
    assert info["short_commit"] == "aaaaaaa"
    assert info["branch"] == "main"
    assert info["build_date"] != "unknown"


def test_branch_resolves_from_packed_refs(tmp_path, monkeypatch):
    """A fresh clone packs its refs, so refs/heads/main is only in packed-refs."""
    from app.services import system_info

    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (tmp_path / ".git" / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted\n" + "b" * 40 + " refs/heads/main\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(system_info, "BASE_DIR", tmp_path)
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    monkeypatch.delenv("GIT_BRANCH", raising=False)
    assert system_info._commit() == "b" * 40
    assert system_info._branch() == "main"


def test_page_renders_when_build_has_no_commit_and_github_is_unreachable(client, monkeypatch):
    """The page must never 500: a stripped .git plus a failed GitHub call still renders."""
    from app.services import system_info

    monkeypatch.setattr(system_info, "_remote_cache", {})

    async def boom(branch):
        return {}

    monkeypatch.setattr("app.routers.admin.system.remote_commit_info", boom)

    _seed("nosha@example.com", Role.SUPER_ADMIN)
    _login(client, "nosha@example.com")
    response = client.get("/admin-panel/system/")
    assert response.status_code == 200
    assert "System Information" in response.text


def test_remote_commit_info_is_cached_and_swallows_failures(monkeypatch):
    import asyncio

    from app.services import system_info

    monkeypatch.setattr(system_info, "_remote_cache", {})
    calls: list[str] = []

    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {"sha": "c" * 40, "commit": {"message": "latest work\n\nbody", "committer": {"date": "2026-12-17T00:00:00Z"}}}

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url):
            calls.append(url)
            return _Response()

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: _Client())

    first = asyncio.run(system_info.remote_commit_info("main"))
    second = asyncio.run(system_info.remote_commit_info("main"))
    assert first["sha"] == "c" * 40 and first["message"] == "latest work"
    assert first == second
    assert len(calls) == 1, "the second call must come from the cache"

    # A network error returns {} rather than raising.
    class _Broken:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url):
            raise OSError("no route to host")

    monkeypatch.setattr(system_info, "_remote_cache", {})
    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: _Broken())
    assert asyncio.run(system_info.remote_commit_info("main")) == {}


def test_write_build_info_resolves_commit_without_git_in_context(tmp_path, monkeypatch):
    """Northflank builds from a file snapshot with no .git. The build step then asks
    GitHub for the branch head, so the image still knows the commit it was built from."""
    from app.services import system_info

    monkeypatch.setattr(system_info, "BASE_DIR", tmp_path)
    monkeypatch.setattr(system_info, "_BUILD_FILE", tmp_path / "build_info.json")
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    monkeypatch.delenv("GIT_BRANCH", raising=False)
    monkeypatch.delenv("BUILD_DATE", raising=False)
    sha = "d" * 40
    monkeypatch.setattr(system_info, "_github_head", lambda branch: sha if branch == "main" else None)

    data = system_info.write_build_info()
    assert data["commit"] == sha
    assert data["branch"] == "main"
    assert data["built_at"] != "unknown"


def test_write_build_info_stays_unknown_when_github_is_unreachable(tmp_path, monkeypatch):
    """An offline build still succeeds; the facts are honestly unknown."""
    from app.services import system_info

    monkeypatch.setattr(system_info, "BASE_DIR", tmp_path)
    monkeypatch.setattr(system_info, "_BUILD_FILE", tmp_path / "build_info.json")
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    monkeypatch.delenv("GIT_BRANCH", raising=False)
    monkeypatch.delenv("BUILD_DATE", raising=False)

    def boom(*args, **kwargs):
        raise OSError("no network in build sandbox")

    monkeypatch.setattr("httpx.get", boom)
    data = system_info.write_build_info()
    assert data["commit"] == "unknown"
    assert data["branch"] == "main"


def test_build_card_does_not_borrow_github_data(client, monkeypatch):
    """Build Information must show what the image knows, never the GitHub head."""
    from app.services import system_info

    _seed("split@example.com", Role.SUPER_ADMIN)
    _login(client, "split@example.com")

    async def fake_remote(branch):
        return {"sha": "e" * 40, "branch": "main", "date": "", "message": "remote head"}

    monkeypatch.setattr("app.routers.admin.system.remote_commit_info", fake_remote)
    monkeypatch.setattr(
        system_info, "build_info",
        lambda: {
            "app_name": "MovieHub", "version": "0.1.0", "commit": "unknown",
            "short_commit": "unknown", "branch": "unknown", "build_date": "unknown",
            "environment": "test", "python": "3.12.0", "platform": "linux", "framework": "FastAPI",
            "database": "SQLite", "server_time": None, "github_url": "https://github.com/ronitanmoy01/botweb",
            "year": 2026,
        },
    )
    html = client.get("/admin-panel/system/").text
    assert "Git Commit SHA" in html and "unknown" in html
    assert "eeeeeee" in html, "the GitHub card still shows the remote head"
    assert "remote head" in html
