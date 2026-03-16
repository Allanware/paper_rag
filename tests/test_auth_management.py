from __future__ import annotations

import os

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from httpx import AsyncClient, ASGITransport

from backend.auth.database import AuthDB
from backend.auth.dependencies import get_current_user
from backend.auth.tokens import create_token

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
    admin = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    token = admin.json()["token"]
    resp = await client.post("/auth/invite", headers={"Authorization": f"Bearer {token}"})
    return resp.json()["code"]


async def _register(client, username="testuser", password="testpw"):
    code = await _make_invite(client)
    resp = await client.post("/auth/register", json={"username": username, "password": password, "invite_code": code})
    return resp.json()["token"]


async def _admin_token(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    return resp.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_list_projects_requires_auth(client):
    resp = await client.get("/projects")
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_create_project_requires_auth(client):
    resp = await client.post("/projects", json={"name": "p1"})
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_create_project_adds_creator_membership(client):
    token = await _register(client, "creator1")
    resp = await client.post("/projects", json={"name": "my-proj"}, headers=_auth(token))
    assert resp.status_code == 200
    resp2 = await client.get("/projects", headers=_auth(token))
    names = [p["name"] for p in resp2.json()]
    assert "my-proj" in names


@pytest.mark.anyio
async def test_non_member_cannot_see_project(client):
    token1 = await _register(client, "user_a")
    token2 = await _register(client, "user_b")
    await client.post("/projects", json={"name": "secret-proj"}, headers=_auth(token1))
    resp = await client.get("/projects", headers=_auth(token2))
    names = [p["name"] for p in resp.json()]
    assert "secret-proj" not in names


@pytest.mark.anyio
async def test_admin_sees_all_projects(client):
    token = await _register(client, "user_c")
    await client.post("/projects", json={"name": "hidden-proj"}, headers=_auth(token))
    admin = await _admin_token(client)
    resp = await client.get("/projects", headers=_auth(admin))
    names = [p["name"] for p in resp.json()]
    assert "hidden-proj" in names


@pytest.mark.anyio
async def test_delete_project_creator_only(client):
    token1 = await _register(client, "owner1")
    token2 = await _register(client, "other1")
    await client.post("/projects", json={"name": "del-proj"}, headers=_auth(token1))
    resp = await client.delete("/projects/del-proj", headers=_auth(token2))
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_delete_project_admin_can(client):
    token = await _register(client, "owner2")
    await client.post("/projects", json={"name": "admin-del"}, headers=_auth(token))
    admin = await _admin_token(client)
    resp = await client.delete("/projects/admin-del", headers=_auth(admin))
    assert resp.status_code == 200


@pytest.mark.anyio
async def test_deleted_user_token_is_rejected(tmp_path):
    db = AuthDB(tmp_path / "users.db")
    user = db.create_user("deleted_user", "testpw")
    token = create_token(
        user_id=user["id"],
        username=user["username"],
        is_admin=False,
        secret="test-secret",
    )
    db.delete_user(user["id"])

    with pytest.raises(HTTPException) as excinfo:
        await get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))

    assert excinfo.value.status_code == 401
