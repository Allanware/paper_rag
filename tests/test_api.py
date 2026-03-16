import os
import pytest
from httpx import AsyncClient, ASGITransport

os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "adminpw")

from backend.main import app


@pytest.fixture
def client():
    import backend.config
    from backend.ingestion.dependencies import get_auth_db
    if backend.config.settings.admin_password:
        db = get_auth_db()
        db.seed_admin(backend.config.settings.admin_username, backend.config.settings.admin_password)

    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test/api")


async def _make_invite(client):
    admin = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    token = admin.json()["token"]
    resp = await client.post("/auth/invite", headers={"Authorization": f"Bearer {token}"})
    return resp.json()["code"]


async def _register(client, username="testuser", password="testpw"):
    code = await _make_invite(client)
    resp = await client.post("/auth/register", json={"username": username, "password": password, "invite_code": code})
    return resp.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_health(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.anyio
async def test_create_project(client):
    token = await _register(client, "api_test_user")
    resp = await client.post("/projects", json={"name": "test-proj", "description": "A test"}, headers=_auth(token))
    assert resp.status_code == 200
    assert resp.json()["name"] == "test-proj"


@pytest.mark.anyio
async def test_list_projects(client):
    token = await _register(client, "api_list_user")
    await client.post("/projects", json={"name": "p1"}, headers=_auth(token))
    resp = await client.get("/projects", headers=_auth(token))
    assert resp.status_code == 200
    assert len(resp.json()) >= 1
