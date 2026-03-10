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
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.anyio
async def test_register(client):
    resp = await client.post("/auth/register", json={"username": "alice", "password": "secret123"})
    assert resp.status_code == 200
    data = resp.json()
    assert "token" in data
    assert data["user"]["username"] == "alice"


@pytest.mark.anyio
async def test_register_duplicate(client):
    await client.post("/auth/register", json={"username": "bob", "password": "pw"})
    resp = await client.post("/auth/register", json={"username": "bob", "password": "pw2"})
    assert resp.status_code == 409


@pytest.mark.anyio
async def test_login(client):
    await client.post("/auth/register", json={"username": "carol", "password": "pw"})
    resp = await client.post("/auth/login", json={"username": "carol", "password": "pw"})
    assert resp.status_code == 200
    assert "token" in resp.json()


@pytest.mark.anyio
async def test_login_wrong_password(client):
    await client.post("/auth/register", json={"username": "dave", "password": "pw"})
    resp = await client.post("/auth/login", json={"username": "dave", "password": "wrong"})
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_me(client):
    reg = await client.post("/auth/register", json={"username": "eve", "password": "pw"})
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
