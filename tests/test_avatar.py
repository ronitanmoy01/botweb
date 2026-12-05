import asyncio
import re

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.main import app
from app.models.user import Role, User
from app.services import avatar_service


def _csrf(html: str) -> str:
    return re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _seed_user(email: str, role: Role = Role.USER) -> User:
    async def run() -> User:
        async with SessionLocal() as session:
            user = User(email=email, password_hash=hash_password("password1234"), display_name="Tester", role=role)
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user
    return asyncio.run(run())


def _login(client: TestClient, email: str, password: str) -> None:
    page = client.get("/login/")
    client.post("/login/", data={"email": email, "password": password, "csrf_token": _csrf(page.text)})


def test_validate_avatar_url_accepts_valid_https_urls():
    assert avatar_service.validate_avatar_url("https://i.ibb.co/example/avatar.jpg") == "https://i.ibb.co/example/avatar.jpg"
    assert avatar_service.validate_avatar_url("https://i.imgur.com/abc123.png") is not None
    assert avatar_service.validate_avatar_url("https://cdn.example.com/image?w=512") is not None


def test_validate_avatar_url_rejects_http():
    assert avatar_service.validate_avatar_url("http://example.com/avatar.jpg") is None


def test_validate_avatar_url_rejects_javascript_scheme():
    assert avatar_service.validate_avatar_url("javascript:alert(1)") is None


def test_validate_avatar_url_rejects_data_uri():
    assert avatar_service.validate_avatar_url("data:image/png;base64,iVBORw0KGgo=") is None


def test_validate_avatar_url_rejects_localhost():
    assert avatar_service.validate_avatar_url("https://localhost/avatar.jpg") is None
    assert avatar_service.validate_avatar_url("https://127.0.0.1/avatar.jpg") is None


def test_validate_avatar_url_rejects_private_ip():
    assert avatar_service.validate_avatar_url("https://192.168.1.1/avatar.jpg") is None
    assert avatar_service.validate_avatar_url("https://10.0.0.1/avatar.jpg") is None


def test_validate_avatar_url_rejects_credentials():
    assert avatar_service.validate_avatar_url("https://user:pass@example.com/avatar.jpg") is None


def test_validate_avatar_url_rejects_too_long():
    long_url = "https://example.com/" + ("a" * 2050)
    assert avatar_service.validate_avatar_url(long_url) is None


def test_get_dicebear_url_generates_consistent_avatar():
    url1 = avatar_service.get_dicebear_url("test-seed")
    url2 = avatar_service.get_dicebear_url("test-seed")
    assert url1 == url2
    assert "test-seed" in url1
    assert url1.startswith("https://api.dicebear.com/")


def test_get_gravatar_url_hashes_email():
    url = avatar_service.get_gravatar_url("test@example.com")
    assert url.startswith("https://www.gravatar.com/avatar/")
    assert "test@example.com" not in url  # email not exposed


def test_avatar_save_and_reset(client):
    user = _seed_user("avatar-user@example.com")
    _login(client, "avatar-user@example.com", "password1234")

    # Save custom avatar
    page = client.get("/profile/edit/")
    response = client.post(
        "/profile/avatar/",
        data={
            "csrf_token": _csrf(page.text),
            "avatar_url": "https://i.ibb.co/HH1pG8T/example.jpg"
        },
        follow_redirects=False
    )
    assert response.status_code == 303

    # Verify avatar saved
    async def check_saved():
        async with SessionLocal() as session:
            result = await session.get(User, user.id)
            assert result.avatar_url == "https://i.ibb.co/HH1pG8T/example.jpg"
            assert result.avatar_source == "custom_url"
            assert result.avatar_updated_at is not None
    asyncio.run(check_saved())

    # Reset avatar
    page = client.get("/profile/edit/")
    response = client.post(
        "/profile/avatar/",
        data={
            "csrf_token": _csrf(page.text),
            "avatar_url": ""
        },
        follow_redirects=False
    )
    assert response.status_code == 303

    # Verify avatar reset
    async def check_reset():
        async with SessionLocal() as session:
            result = await session.get(User, user.id)
            assert result.avatar_url is None
            assert result.avatar_source is None
    asyncio.run(check_reset())


def test_avatar_rejects_invalid_url(client):
    _seed_user("reject-test@example.com")
    _login(client, "reject-test@example.com", "password1234")

    page = client.get("/profile/edit/")
    response = client.post(
        "/profile/avatar/",
        data={
            "csrf_token": _csrf(page.text),
            "avatar_url": "http://insecure.com/avatar.jpg"
        },
        follow_redirects=True
    )
    assert "Invalid avatar URL" in response.text


def test_avatar_appears_in_header(client):
    user = _seed_user("header-avatar@example.com")

    # Set avatar
    async def set_avatar():
        async with SessionLocal() as session:
            u = await session.get(User, user.id)
            u.avatar_url = "https://i.ibb.co/test/avatar.jpg"
            await session.commit()
    asyncio.run(set_avatar())

    _login(client, "header-avatar@example.com", "password1234")
    response = client.get("/")

    assert 'src="https://i.ibb.co/test/avatar.jpg"' in response.text
    assert 'rounded-full' in response.text


def test_avatar_appears_in_profile(client):
    user = _seed_user("profile-avatar@example.com")

    async def set_avatar():
        async with SessionLocal() as session:
            u = await session.get(User, user.id)
            u.avatar_url = "https://i.ibb.co/profile/pic.jpg"
            await session.commit()
    asyncio.run(set_avatar())

    _login(client, "profile-avatar@example.com", "password1234")
    response = client.get("/profile/")

    assert 'src="https://i.ibb.co/profile/pic.jpg"' in response.text


def test_fallback_avatar_for_user_without_custom_url(client):
    user = _seed_user("fallback-test@example.com")
    _login(client, "fallback-test@example.com", "password1234")

    response = client.get("/profile/")
    # Should show DiceBear avatar based on user ID
    assert "api.dicebear.com" in response.text
