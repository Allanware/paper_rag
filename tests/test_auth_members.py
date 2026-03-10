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


@pytest.mark.anyio
async def test_creator_transfer_and_leave(client):
    owner = await _register(client, "tl-owner")
    member_token = await _register(client, "tl-member")
    await client.post("/projects", json={"name": "tl-proj"}, headers=_auth(owner))
    await client.post("/projects/tl-proj/members", json={"username": "tl-member"}, headers=_auth(owner))
    members = (await client.get("/projects/tl-proj/members", headers=_auth(owner))).json()
    member_id = next(m["id"] for m in members if m["username"] == "tl-member")
    resp = await client.post(
        "/projects/tl-proj/transfer",
        json={"new_creator_id": member_id},
        headers=_auth(owner),
    )
    assert resp.status_code == 200
    assert resp.json()["new_creator"] == "tl-member"
    assert resp.json()["caller_removed"] is True
    # Old creator is no longer a member
    updated = (await client.get("/projects/tl-proj/members", headers=_auth(member_token))).json()
    assert not any(m["username"] == "tl-owner" for m in updated)
    assert next(m for m in updated if m["username"] == "tl-member")["is_creator"] is True


@pytest.mark.anyio
async def test_creator_transfer_needs_member(client):
    owner = await _register(client, "tn-owner")
    await client.post("/projects", json={"name": "tn-proj"}, headers=_auth(owner))
    resp = await client.post(
        "/projects/tn-proj/transfer",
        json={"new_creator_id": 99999},
        headers=_auth(owner),
    )
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_admin_transfer_without_removing(client):
    owner = await _register(client, "at-owner")
    await _register(client, "at-member")
    admin_token = await _admin_token(client)
    await client.post("/projects", json={"name": "at-proj"}, headers=_auth(owner))
    await client.post("/projects/at-proj/members", json={"username": "at-member"}, headers=_auth(owner))
    members = (await client.get("/projects/at-proj/members", headers=_auth(admin_token))).json()
    member_id = next(m["id"] for m in members if m["username"] == "at-member")
    resp = await client.post(
        "/projects/at-proj/transfer",
        json={"new_creator_id": member_id},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["caller_removed"] is False
    # Both members still exist, creator transferred
    updated = (await client.get("/projects/at-proj/members", headers=_auth(admin_token))).json()
    assert len(updated) == 2
    assert next(m for m in updated if m["username"] == "at-member")["is_creator"] is True
    assert next(m for m in updated if m["username"] == "at-owner")["is_creator"] is False


@pytest.mark.anyio
async def test_non_creator_cannot_transfer(client):
    owner = await _register(client, "nc2-owner")
    member_token = await _register(client, "nc2-member")
    await client.post("/projects", json={"name": "nc2-proj"}, headers=_auth(owner))
    await client.post("/projects/nc2-proj/members", json={"username": "nc2-member"}, headers=_auth(owner))
    members = (await client.get("/projects/nc2-proj/members", headers=_auth(owner))).json()
    owner_id = next(m["id"] for m in members if m["username"] == "nc2-owner")
    resp = await client.post(
        "/projects/nc2-proj/transfer",
        json={"new_creator_id": owner_id},
        headers=_auth(member_token),
    )
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_creator_cannot_kick_self(client):
    owner = await _register(client, "sk-owner")
    await client.post("/projects", json={"name": "sk-proj"}, headers=_auth(owner))
    members = (await client.get("/projects/sk-proj/members", headers=_auth(owner))).json()
    owner_id = next(m["id"] for m in members if m["username"] == "sk-owner")
    resp = await client.delete(f"/projects/sk-proj/members/{owner_id}", headers=_auth(owner))
    assert resp.status_code == 400
    assert "Delete the project instead" in resp.json()["detail"]


@pytest.mark.anyio
async def test_admin_kick_creator_transfers_to_next_member(client):
    owner = await _register(client, "tk-owner")
    await _register(client, "tk-member")
    admin_token = await _admin_token(client)
    await client.post("/projects", json={"name": "tk-proj"}, headers=_auth(owner))
    await client.post("/projects/tk-proj/members", json={"username": "tk-member"}, headers=_auth(owner))
    members = (await client.get("/projects/tk-proj/members", headers=_auth(admin_token))).json()
    creator_id = next(m["id"] for m in members if m["username"] == "tk-owner")
    resp = await client.delete(f"/projects/tk-proj/members/{creator_id}", headers=_auth(admin_token))
    assert resp.status_code == 200
    data = resp.json()
    assert data["new_creator"] == "tk-member"
    # Verify new creator can add members (proves creator role transferred)
    await _register(client, "tk-new")
    resp2 = await client.get("/projects/tk-proj/members", headers=_auth(admin_token))
    new_members = resp2.json()
    new_creator = next(m for m in new_members if m["username"] == "tk-member")
    assert new_creator["is_creator"] is True


@pytest.mark.anyio
async def test_admin_kick_creator_chooses_new_creator(client):
    owner = await _register(client, "ch-owner")
    await _register(client, "ch-member1")
    await _register(client, "ch-member2")
    admin_token = await _admin_token(client)
    await client.post("/projects", json={"name": "ch-proj"}, headers=_auth(owner))
    await client.post("/projects/ch-proj/members", json={"username": "ch-member1"}, headers=_auth(owner))
    await client.post("/projects/ch-proj/members", json={"username": "ch-member2"}, headers=_auth(owner))
    members = (await client.get("/projects/ch-proj/members", headers=_auth(admin_token))).json()
    creator_id = next(m["id"] for m in members if m["username"] == "ch-owner")
    chosen_id = next(m["id"] for m in members if m["username"] == "ch-member2")
    # Admin picks ch-member2 instead of default ch-member1
    resp = await client.delete(
        f"/projects/ch-proj/members/{creator_id}",
        params={"new_creator_id": chosen_id},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["new_creator"] == "ch-member2"
    # Verify ch-member2 is actually the creator
    updated = (await client.get("/projects/ch-proj/members", headers=_auth(admin_token))).json()
    assert next(m for m in updated if m["username"] == "ch-member2")["is_creator"] is True
    assert not any(m["is_creator"] for m in updated if m["username"] == "ch-member1")


@pytest.mark.anyio
async def test_admin_kick_creator_no_members_deletes_project(client):
    owner = await _register(client, "dp-owner")
    admin_token = await _admin_token(client)
    await client.post("/projects", json={"name": "dp-proj"}, headers=_auth(owner))
    members = (await client.get("/projects/dp-proj/members", headers=_auth(admin_token))).json()
    creator_id = next(m["id"] for m in members if m["username"] == "dp-owner")
    resp = await client.delete(f"/projects/dp-proj/members/{creator_id}", headers=_auth(admin_token))
    assert resp.status_code == 200
    assert resp.json()["project_deleted"] is True
    # Verify project no longer exists
    projects = (await client.get("/projects", headers=_auth(admin_token))).json()
    assert not any(p["name"] == "dp-proj" for p in projects)


# ── Delete user endpoint ──


@pytest.mark.anyio
async def test_admin_delete_user(client):
    token = await _register(client, "del-target")
    admin_token = await _admin_token(client)
    resp = await client.delete("/auth/users/0", headers=_auth(admin_token))
    # Find actual user id
    users = (await client.get("/auth/users", headers=_auth(admin_token))).json()
    target = next(u for u in users if u["username"] == "del-target")
    resp = await client.delete(f"/auth/users/{target['id']}", headers=_auth(admin_token))
    assert resp.status_code == 200
    assert resp.json()["deleted_user_id"] == target["id"]
    # User no longer in list
    users_after = (await client.get("/auth/users", headers=_auth(admin_token))).json()
    assert not any(u["username"] == "del-target" for u in users_after)


@pytest.mark.anyio
async def test_non_admin_cannot_delete_user(client):
    token = await _register(client, "nonadmin-del")
    await _register(client, "victim")
    users = (await client.get("/auth/users", headers=_auth(token))).json()
    victim = next(u for u in users if u["username"] == "victim")
    resp = await client.delete(f"/auth/users/{victim['id']}", headers=_auth(token))
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_admin_cannot_delete_self(client):
    admin_token = await _admin_token(client)
    me = (await client.get("/auth/me", headers=_auth(admin_token))).json()
    resp = await client.delete(f"/auth/users/{me['id']}", headers=_auth(admin_token))
    assert resp.status_code == 400
    assert "yourself" in resp.json()["detail"]


@pytest.mark.anyio
async def test_admin_cannot_delete_another_admin(client):
    # Seed a second admin via the DB directly
    from backend.ingestion.dependencies import get_auth_db
    db = get_auth_db()
    db.seed_admin("admin2", "pw2")
    admin_token = await _admin_token(client)
    users = (await client.get("/auth/users", headers=_auth(admin_token))).json()
    admin2 = next(u for u in users if u["username"] == "admin2")
    resp = await client.delete(f"/auth/users/{admin2['id']}", headers=_auth(admin_token))
    assert resp.status_code == 400
    assert "admin" in resp.json()["detail"].lower()


@pytest.mark.anyio
async def test_delete_user_transfers_creator(client):
    owner_token = await _register(client, "du-owner")
    await _register(client, "du-member")
    admin_token = await _admin_token(client)
    await client.post("/projects", json={"name": "du-proj"}, headers=_auth(owner_token))
    await client.post("/projects/du-proj/members", json={"username": "du-member"}, headers=_auth(owner_token))
    users = (await client.get("/auth/users", headers=_auth(admin_token))).json()
    owner_id = next(u["id"] for u in users if u["username"] == "du-owner")
    resp = await client.delete(f"/auth/users/{owner_id}", headers=_auth(admin_token))
    assert resp.status_code == 200
    assert resp.json()["deleted_projects"] == []
    # Project still exists, du-member is now creator
    members = (await client.get("/projects/du-proj/members", headers=_auth(admin_token))).json()
    assert len(members) == 1
    assert members[0]["username"] == "du-member"
    assert members[0]["is_creator"] is True


@pytest.mark.anyio
async def test_delete_user_deletes_solo_project(client):
    owner_token = await _register(client, "solo-owner")
    admin_token = await _admin_token(client)
    await client.post("/projects", json={"name": "solo-proj"}, headers=_auth(owner_token))
    users = (await client.get("/auth/users", headers=_auth(admin_token))).json()
    owner_id = next(u["id"] for u in users if u["username"] == "solo-owner")
    resp = await client.delete(f"/auth/users/{owner_id}", headers=_auth(admin_token))
    assert resp.status_code == 200
    assert "solo-proj" in resp.json()["deleted_projects"]
    # Project no longer exists
    projects = (await client.get("/projects", headers=_auth(admin_token))).json()
    assert not any(p["name"] == "solo-proj" for p in projects)


@pytest.mark.anyio
async def test_delete_nonexistent_user(client):
    admin_token = await _admin_token(client)
    resp = await client.delete("/auth/users/99999", headers=_auth(admin_token))
    assert resp.status_code == 404
