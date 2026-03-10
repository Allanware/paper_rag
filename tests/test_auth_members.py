from __future__ import annotations

import os
import pytest
from httpx import AsyncClient, ASGITransport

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


async def _register(client, username, password="pw"):
    resp = await client.post("/auth/register", json={"username": username, "password": password})
    return resp.json()["token"]


async def _admin_token(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    return resp.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_list_members(client):
    token = await _register(client, "mem-owner")
    await client.post("/projects", json={"name": "mem-proj"}, headers=_auth(token))
    resp = await client.get("/projects/mem-proj/members", headers=_auth(token))
    assert resp.status_code == 200
    members = resp.json()
    assert any(m["username"] == "mem-owner" for m in members)


@pytest.mark.anyio
async def test_add_member(client):
    owner_token = await _register(client, "add-owner")
    await _register(client, "add-member")
    await client.post("/projects", json={"name": "add-proj"}, headers=_auth(owner_token))
    resp = await client.post(
        "/projects/add-proj/members",
        json={"username": "add-member"},
        headers=_auth(owner_token),
    )
    assert resp.status_code == 200
    members_resp = await client.get("/projects/add-proj/members", headers=_auth(owner_token))
    usernames = [m["username"] for m in members_resp.json()]
    assert "add-member" in usernames


@pytest.mark.anyio
async def test_non_creator_cannot_add_member(client):
    owner = await _register(client, "nc-owner")
    member_token = await _register(client, "nc-member")
    await _register(client, "nc-target")
    await client.post("/projects", json={"name": "nc-proj"}, headers=_auth(owner))
    await client.post("/projects/nc-proj/members", json={"username": "nc-member"}, headers=_auth(owner))
    resp = await client.post(
        "/projects/nc-proj/members",
        json={"username": "nc-target"},
        headers=_auth(member_token),
    )
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_remove_member(client):
    owner = await _register(client, "rm-owner")
    await _register(client, "rm-member")
    await client.post("/projects", json={"name": "rm-proj"}, headers=_auth(owner))
    await client.post("/projects/rm-proj/members", json={"username": "rm-member"}, headers=_auth(owner))
    members = (await client.get("/projects/rm-proj/members", headers=_auth(owner))).json()
    member_id = next(m["id"] for m in members if m["username"] == "rm-member")
    resp = await client.delete(f"/projects/rm-proj/members/{member_id}", headers=_auth(owner))
    assert resp.status_code == 200


@pytest.mark.anyio
async def test_non_member_cannot_list_members(client):
    owner = await _register(client, "vis-owner")
    outsider = await _register(client, "vis-outsider")
    await client.post("/projects", json={"name": "vis-proj"}, headers=_auth(owner))
    resp = await client.get("/projects/vis-proj/members", headers=_auth(outsider))
    assert resp.status_code == 403
