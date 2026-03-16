from __future__ import annotations

import os
import pytest
from httpx import AsyncClient, ASGITransport

# Set test config before importing app
os.environ["JWT_SECRET"] = "test-secret"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "adminpw"

from backend.main import app


@pytest.fixture
def client():
    # Seed admin user (mirrors lifespan, which doesn't run under ASGITransport)
    import backend.config
    from backend.ingestion.dependencies import get_auth_db
    if backend.config.settings.admin_password:
        db = get_auth_db()
        db.seed_admin(backend.config.settings.admin_username, backend.config.settings.admin_password)

    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test/api")


async def _make_invite(client):
    """Login as admin and create a single-use invite code."""
    admin = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    token = admin.json()["token"]
    resp = await client.post("/auth/invite", headers={"Authorization": f"Bearer {token}"})
    return resp.json()["code"]


async def _register(client, username, password="secret123"):
    """Create an invite code and register a new user."""
    code = await _make_invite(client)
    return await client.post(
        "/auth/register",
        json={"username": username, "password": password, "invite_code": code},
    )


@pytest.mark.anyio
async def test_register(client):
    resp = await _register(client, "alice", "secret123")
    assert resp.status_code == 200
    data = resp.json()
    assert "token" in data
    assert data["user"]["username"] == "alice"


@pytest.mark.anyio
async def test_register_duplicate(client):
    await _register(client, "bob", "testpw")
    resp = await _register(client, "bob", "testpw2")
    assert resp.status_code == 409


@pytest.mark.anyio
async def test_login(client):
    await _register(client, "carol", "testpw")
    resp = await client.post("/auth/login", json={"username": "carol", "password": "testpw"})
    assert resp.status_code == 200
    assert "token" in resp.json()


@pytest.mark.anyio
async def test_login_wrong_password(client):
    await _register(client, "dave", "testpw")
    resp = await client.post("/auth/login", json={"username": "dave", "password": "wrong"})
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_me(client):
    reg = await _register(client, "eve", "testpw")
    token = reg.json()["token"]
    resp = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["username"] == "eve"


@pytest.mark.anyio
async def test_me_no_token(client):
    resp = await client.get("/auth/me")
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_admin_login(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["user"]["is_admin"] is True


@pytest.mark.anyio
async def test_me_returns_int_id(client):
    reg = await _register(client, "frank", "testpw")
    token = reg.json()["token"]
    resp = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["id"], int)
    assert data["username"] == "frank"
    assert data["is_admin"] is False


@pytest.mark.anyio
async def test_users_unauthenticated(client):
    resp = await client.get("/auth/users")
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_users_as_regular_user(client):
    # Register two regular users
    r1 = await _register(client, "user_a", "testpw")
    await _register(client, "user_b", "testpw")
    token = r1.json()["token"]
    resp = await client.get("/auth/users", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    users = resp.json()
    assert len(users) >= 2
    # Non-admin should only see id and username, not is_admin or created_at
    for u in users:
        assert "id" in u
        assert "username" in u
        assert "is_admin" not in u
        assert "created_at" not in u


@pytest.mark.anyio
async def test_users_as_admin(client):
    await _register(client, "user_c", "testpw")
    login = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    token = login.json()["token"]
    resp = await client.get("/auth/users", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    users = resp.json()
    assert len(users) >= 2
    # Admin should see all fields
    for u in users:
        assert "id" in u
        assert "username" in u
        assert "is_admin" in u
        assert "created_at" in u
