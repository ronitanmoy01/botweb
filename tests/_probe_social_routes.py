import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "path",
    [
        "/friends/",
        "/friends/requests/",
        "/messages/",
        "/notifications/",
        "/settings/privacy/",
        "/friends/blocked/",
        "/messages/search/",
    ],
)
def test_social_routes_require_auth(client, path):
    """Anonymous visitors must be redirected to login, proving the routes exist."""
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 303, f"{path} -> {r.status_code}"


def test_members_directory_is_public(client):
    r = client.get("/members/", follow_redirects=False)
    assert r.status_code == 200, f"/members/ -> {r.status_code}"
