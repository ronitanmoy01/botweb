"""Poster/backdrop image links and admin vault links (no server-side uploads)."""

import asyncio
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.main import app
from app.models.catalog import Movie, Series
from app.models.user import Role, User
from app.models.vault import VaultLink, VaultStatus
from app.services.media import image_url

POSTER = "https://images.example.com/poster.jpg"
BACKDROP = "https://images.example.com/backdrop.jpg"


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _seed(email: str, role: Role = Role.ADMIN) -> uuid.UUID:
    async def run() -> uuid.UUID:
        async with SessionLocal() as session:
            user = User(
                email=email, password_hash=hash_password("password1234"), display_name="T", role=role, is_active=True
            )
            session.add(user)
            await session.commit()
            return user.id

    return asyncio.run(run())


def _login(client: TestClient, email: str) -> None:
    page = client.get("/login/")
    client.post("/login/", data={"email": email, "password": "password1234", "csrf_token": _csrf(page.text)})


@pytest.mark.parametrize("value", ["", "   "])
def test_image_url_blank_is_none(value):
    assert image_url(value, "Poster URL", []) is None


@pytest.mark.parametrize(
    "value",
    ["http://example.com/a.jpg", "javascript:alert(1)", "data:image/png;base64,x", "https://localhost/a.jpg"],
)
def test_image_url_rejects_non_https_and_unsafe(value):
    errors: list[str] = []
    assert image_url(value, "Poster URL", errors) is None
    assert errors == ["Poster URL must be a valid HTTPS image URL"]


def test_image_url_accepts_https():
    errors: list[str] = []
    assert image_url(POSTER, "Poster URL", errors) == POSTER
    assert errors == []


def test_admin_movie_form_stores_poster_and_backdrop_urls(client):
    _seed("admin@uploads.example")
    _login(client, "admin@uploads.example")
    page = client.get("/admin-panel/movies/new/")
    response = client.post(
        "/admin-panel/movies/new/",
        data={
            "csrf_token": _csrf(page.text),
            "title": "URL Poster Movie",
            "status": "published",
            "poster_url": POSTER,
            "backdrop_url": BACKDROP,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303

    async def fetch() -> Movie | None:
        async with SessionLocal() as session:
            return await session.scalar(select(Movie).where(Movie.title == "URL Poster Movie"))

    movie = asyncio.run(fetch())
    assert movie.poster_path == POSTER
    assert movie.backdrop_path == BACKDROP


def test_admin_movie_form_rejects_invalid_poster_url(client):
    _seed("admin2@uploads.example")
    _login(client, "admin2@uploads.example")
    page = client.get("/admin-panel/movies/new/")
    response = client.post(
        "/admin-panel/movies/new/",
        data={"csrf_token": _csrf(page.text), "title": "Bad Poster", "poster_url": "javascript:alert(1)"},
    )
    assert response.status_code == 400
    assert "Poster URL" in response.text


def test_admin_movie_edit_blank_poster_url_removes_image(client):
    _seed("admin5@uploads.example")
    _login(client, "admin5@uploads.example")
    page = client.get("/admin-panel/movies/new/")
    client.post(
        "/admin-panel/movies/new/",
        data={
            "csrf_token": _csrf(page.text),
            "title": "Poster Removal Movie",
            "status": "published",
            "poster_url": POSTER,
            "backdrop_url": BACKDROP,
        },
    )

    async def fetch() -> Movie | None:
        async with SessionLocal() as session:
            return await session.scalar(select(Movie).where(Movie.title == "Poster Removal Movie"))

    movie = asyncio.run(fetch())
    page = client.get(f"/admin-panel/movies/{movie.id}/edit/")
    client.post(
        f"/admin-panel/movies/{movie.id}/edit/",
        data={"csrf_token": _csrf(page.text), "title": "Poster Removal Movie", "status": "published"},
        follow_redirects=False,
    )

    async def refetch() -> Movie | None:
        async with SessionLocal() as session:
            return await session.get(Movie, movie.id)

    movie = asyncio.run(refetch())
    assert movie.poster_path is None
    assert movie.backdrop_path is None


def test_admin_form_adds_approved_vault_links_and_they_render(client):
    _seed("admin3@uploads.example")
    _login(client, "admin3@uploads.example")
    page = client.get("/admin-panel/series/new/")
    response = client.post(
        "/admin-panel/series/new/",
        data={
            "csrf_token": _csrf(page.text),
            "title": "Vault Series",
            "status": "published",
            "vault_labels": ["Server 1", "Server 2"],
            "vault_urls": ["https://files.example.com/1", "https://files.example.com/2"],
        },
        follow_redirects=False,
    )
    assert response.status_code == 303

    async def fetch() -> Series | None:
        async with SessionLocal() as session:
            return await session.scalar(select(Series).where(Series.title == "Vault Series"))

    series = asyncio.run(fetch())

    async def links() -> list[VaultLink]:
        async with SessionLocal() as session:
            return list((await session.scalars(select(VaultLink).where(VaultLink.series_id == series.id))).all())

    rows = asyncio.run(links())
    assert len(rows) == 2
    assert all(row.status == VaultStatus.APPROVED for row in rows)

    detail = client.get(f"/series/{series.slug}/")
    assert detail.status_code == 200
    assert "https://files.example.com/1" in detail.text


def test_admin_edit_changes_removes_and_adds_vault_links(client):
    _seed("admin6@uploads.example")
    _login(client, "admin6@uploads.example")
    page = client.get("/admin-panel/series/new/")
    client.post(
        "/admin-panel/series/new/",
        data={
            "csrf_token": _csrf(page.text),
            "title": "Vault Edit Series",
            "status": "published",
            "vault_labels": ["Server 1", "Server 2"],
            "vault_urls": ["https://files.example.com/1", "https://files.example.com/2"],
        },
    )

    async def fetch() -> Series | None:
        async with SessionLocal() as session:
            return await session.scalar(select(Series).where(Series.title == "Vault Edit Series"))

    series = asyncio.run(fetch())

    async def links() -> list[VaultLink]:
        async with SessionLocal() as session:
            return list((await session.scalars(select(VaultLink).where(VaultLink.series_id == series.id))).all())

    old = asyncio.run(links())
    first, second = sorted(old, key=lambda r: r.label)
    edit = client.get(f"/admin-panel/series/{series.id}/edit/")
    response = client.post(
        f"/admin-panel/series/{series.id}/edit/",
        data={
            "csrf_token": _csrf(edit.text),
            "title": "Vault Edit Series",
            "status": "published",
            "vault_ids": [str(first.id), str(second.id), "", ""],
            "vault_labels": ["Server 1 edited", "Server 2", "Server 3", "Server 4"],
            "vault_urls": [
                "https://files.example.com/edited",
                "",
                "https://files.example.com/3",
                "https://files.example.com/4",
            ],
        },
        follow_redirects=False,
    )
    assert response.status_code == 303

    rows = asyncio.run(links())
    by_label = {row.label: row for row in rows}
    assert set(by_label) == {"Server 1 edited", "Server 3", "Server 4"}
    assert by_label["Server 1 edited"].id == first.id
    assert by_label["Server 1 edited"].url == "https://files.example.com/edited"
    assert by_label["Server 3"].url == "https://files.example.com/3"
    assert by_label["Server 4"].url == "https://files.example.com/4"


def test_import_imdb_saves_series(client, monkeypatch):
    _seed("admin4@uploads.example")
    _login(client, "admin4@uploads.example")

    import app.scripts.import_imdb as imp

    class FakeV2:
        def get_title_details(self, url):
            return {
                "title": "Imported Series",
                "year": 2008,
                "original_title": "Imported Series",
                "is_series": True,
                "is_episode": False,
                "plot": "A chemistry teacher turns to crime.",
                "plotsummary": "A chemistry teacher turns to crime.",
                "rating": {"value": 9.5, "vote_count": 2000000},
                "metascore": {"score": 99},
                "image": {"link": None},
                "runtime_minutes": None,
                "certificate": "TV-MA",
                "genres": ["Crime", "Drama"],
                "spoken_languages": ["English"],
                "countries_of_origin": ["United States"],
                "directors": [],
                "writers": [],
                "stars": [],
                "creators": [],
                "awards": {},
                "box_office": {},
            }

    monkeypatch.setattr(imp, "load_v2", lambda: FakeV2())

    csrf = _csrf(client.get("/admin-panel/series/").text)
    response = client.post(
        "/admin-panel/series/import-imdb/",
        data={"url": "https://www.imdb.com/title/tt0903747/", "csrf_token": csrf},
        follow_redirects=False,
    )
    assert response.status_code == 303

    async def count() -> int:
        async with SessionLocal() as session:
            return len((await session.scalars(select(Series))).all())

    assert asyncio.run(count()) == 1
