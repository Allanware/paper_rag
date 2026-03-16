"""Edge-case tests for authentication and access control.

Covers token manipulation, boundary inputs, privilege escalation,
cross-user access, and optional-auth behavior that the happy-path
test suite does not exercise.
"""
from __future__ import annotations

import os
import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from httpx import AsyncClient, ASGITransport

os.environ["JWT_SECRET"] = "test-secret"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "adminpw"

from backend.auth.database import AuthDB
from backend.auth.dependencies import get_current_user
from backend.auth.router import RegisterRequest, delete_user, register
from backend.auth.tokens import create_token, decode_token
from backend.config import settings
from backend.main import app
from backend.project_service import ProjectLifecycleService
from backend.retrieval.router import QueryRequest, query


# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    import backend.config
    from backend.ingestion.dependencies import get_auth_db
    if backend.config.settings.admin_password:
        db = get_auth_db()
        db.seed_admin(backend.config.settings.admin_username, backend.config.settings.admin_password)
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test/api")


@pytest.fixture
def db(tmp_path):
    return AuthDB(tmp_path / "edge.db")


async def _make_invite(client):
    admin = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    token = admin.json()["token"]
    resp = await client.post("/auth/invite", headers={"Authorization": f"Bearer {token}"})
    return resp.json()["code"]


async def _register(client, username, password="testpw"):
    code = await _make_invite(client)
    resp = await client.post("/auth/register", json={"username": username, "password": password, "invite_code": code})
    return resp.json()["token"]


async def _admin_token(client):
    resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
    return resp.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


# ===========================================================================
# 1. TOKEN EDGE CASES
# ===========================================================================

class TestTokenEdgeCases:
    def test_expired_token_rejected(self):
        """A token whose exp is in the past must decode to None."""
        from datetime import datetime, timedelta, timezone
        from jose import jwt

        exp = datetime.now(timezone.utc) - timedelta(seconds=10)
        payload = {"sub": "1", "username": "alice", "is_admin": False, "exp": exp}
        token = jwt.encode(payload, "test-secret", algorithm="HS256")
        assert decode_token(token, secret="test-secret") is None

    @pytest.mark.anyio
    async def test_expired_token_401_on_me(self, client):
        """Expired token should yield 401 on a protected endpoint."""
        from datetime import datetime, timedelta, timezone
        from jose import jwt

        exp = datetime.now(timezone.utc) - timedelta(seconds=10)
        payload = {"sub": "1", "username": "x", "is_admin": False, "exp": exp}
        token = jwt.encode(payload, "test-secret", algorithm="HS256")
        resp = await client.get("/auth/me", headers=_auth(token))
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_malformed_bearer_prefix(self, client):
        """Using 'Basic' instead of 'Bearer' should be rejected."""
        resp = await client.get("/auth/me", headers={"Authorization": "Basic abc123"})
        assert resp.status_code in (401, 403)

    @pytest.mark.anyio
    async def test_empty_bearer_token(self, client):
        """'Bearer ' with trailing space but no token."""
        resp = await client.get("/auth/me", headers={"Authorization": "Bearer "})
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_garbage_token(self, client):
        """Random string as token yields 401."""
        resp = await client.get("/auth/me", headers=_auth("not.a.jwt.at.all"))
        assert resp.status_code == 401

    def test_tampered_admin_flag_rejected(self):
        """Modifying is_admin in a token without re-signing must fail decode."""
        from jose import jwt

        token = create_token(user_id=99, username="hacker", is_admin=False, secret="test-secret")
        # Decode without verification, tamper, re-encode with WRONG key
        payload = jwt.decode(token, "test-secret", algorithms=["HS256"])
        payload["is_admin"] = True
        tampered = jwt.encode(payload, "wrong-secret", algorithm="HS256")
        assert decode_token(tampered, secret="test-secret") is None

    def test_sub_type_coercion(self):
        """sub is stored as str in JWT but decoded back to int."""
        token = create_token(user_id=42, username="u", is_admin=False, secret="s")
        payload = decode_token(token, secret="s")
        assert isinstance(payload["sub"], int)
        assert payload["sub"] == 42

    @pytest.mark.anyio
    async def test_deleted_user_token_rejected(self, tmp_path):
        """A token for a deleted user must no longer authenticate."""
        db = AuthDB(tmp_path / "deleted-user.db")
        user = db.create_user("deleted_user", "pw")
        token = create_token(
            user_id=user["id"],
            username=user["username"],
            is_admin=False,
            secret="test-secret",
        )
        db.delete_user(user["id"])

        with patch("backend.auth.dependencies.get_auth_db", return_value=db, create=True):
            with pytest.raises(HTTPException) as excinfo:
                await get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))

        assert excinfo.value.status_code == 401


# ===========================================================================
# 2. LOGIN & REGISTRATION EDGE CASES
# ===========================================================================

class TestLoginRegistrationEdges:
    @pytest.mark.anyio
    async def test_login_nonexistent_user(self, client):
        resp = await client.post("/auth/login", json={"username": "ghost", "password": "pw"})
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_register_empty_username(self, client):
        """Empty username should 422 (min_length=3 validation)."""
        code = await _make_invite(client)
        resp = await client.post("/auth/register", json={"username": "", "password": "testpw", "invite_code": code})
        assert resp.status_code == 422

    @pytest.mark.anyio
    async def test_register_empty_password(self, client):
        """Empty password should 422 (min_length=6 validation)."""
        code = await _make_invite(client)
        resp = await client.post("/auth/register", json={"username": "emptypw", "password": "", "invite_code": code})
        assert resp.status_code == 422

    @pytest.mark.anyio
    async def test_register_duplicate_of_admin(self, client):
        """Registering with the admin username should 409."""
        code = await _make_invite(client)
        resp = await client.post("/auth/register", json={"username": "admin", "password": "anything", "invite_code": code})
        assert resp.status_code == 409

    @pytest.mark.anyio
    async def test_register_username_case_sensitivity(self, client):
        """Usernames are case-sensitive in SQLite by default."""
        await _register(client, "CaseName")
        # "casename" should be a different user
        code = await _make_invite(client)
        resp = await client.post("/auth/register", json={"username": "casename", "password": "testpw", "invite_code": code})
        assert resp.status_code == 200  # different user

    @pytest.mark.anyio
    async def test_login_wrong_case_username(self, client):
        """Login must match exact case."""
        await _register(client, "ExactCase", password="testpw")
        resp = await client.post("/auth/login", json={"username": "exactcase", "password": "testpw"})
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_login_missing_fields(self, client):
        """Missing required fields should 422."""
        resp = await client.post("/auth/login", json={"username": "only"})
        assert resp.status_code == 422
        resp = await client.post("/auth/login", json={})
        assert resp.status_code == 422

    @pytest.mark.anyio
    async def test_register_missing_fields(self, client):
        """Missing required fields (username or invite_code) should 422."""
        resp = await client.post("/auth/register", json={"password": "testpw"})
        assert resp.status_code == 422

    @pytest.mark.anyio
    async def test_register_special_chars_in_username(self, client):
        """Usernames with special characters are now rejected by pattern validation."""
        code = await _make_invite(client)
        resp = await client.post("/auth/register", json={"username": "user@lab.org", "password": "testpw", "invite_code": code})
        # Pattern ^[a-zA-Z0-9_]+$ rejects '@' and '.'
        assert resp.status_code == 422

    @pytest.mark.anyio
    async def test_register_returns_non_admin_token(self, client):
        """Newly registered users must not be admin."""
        code = await _make_invite(client)
        resp = await client.post("/auth/register", json={"username": "normie", "password": "testpw", "invite_code": code})
        data = resp.json()
        assert data["user"]["is_admin"] is False
        payload = decode_token(data["token"], secret=settings.jwt_secret)
        assert payload["is_admin"] is False

    @pytest.mark.anyio
    async def test_login_returns_correct_admin_flag(self, client):
        """Admin login must return is_admin=True in both user and token."""
        resp = await client.post("/auth/login", json={"username": "admin", "password": "adminpw"})
        data = resp.json()
        assert data["user"]["is_admin"] is True
        payload = decode_token(data["token"], secret=settings.jwt_secret)
        assert payload["is_admin"] is True


class TestDeleteUserRollback:
    def test_delete_user_stale_transfer_target_returns_controlled_http_error(self, tmp_path):
        """A stale creator-transfer target during delete_user should become a controlled HTTP error."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        other = db.create_user("other", "secretpw")
        pm.create("proj", "")
        db.add_project_member("proj", target["id"], is_creator=True)
        db.add_project_member("proj", other["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(db, "transfer_creator", side_effect=ValueError("target vanished")):
            with pytest.raises(HTTPException) as excinfo:
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert excinfo.value.status_code == 409
        assert "target vanished" in excinfo.value.detail
        assert db.get_user(target["id"]) is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == target["id"] and m["is_creator"] for m in members), members

    def test_delete_user_does_not_partially_transfer_projects_when_later_stage_delete_fails(self, tmp_path):
        """User deletion should not mutate earlier owned projects if a solo project stage_delete aborts."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        other = db.create_user("other", "secretpw")
        pm.create("proj-a", "")
        pm.create("proj-b", "")
        db.add_project_member("proj-a", target["id"], is_creator=True)
        db.add_project_member("proj-a", other["id"])
        db.add_project_member("proj-b", target["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        original_stage = pm.stage_delete
        def flaky_stage(name: str):
            if name == "proj-b":
                raise RuntimeError("stage delete failed")
            return original_stage(name)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(pm, "stage_delete", side_effect=flaky_stage):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        members = db.list_project_members("proj-a")
        assert any(m["id"] == target["id"] and m["is_creator"] for m in members), members

    def test_delete_user_does_not_delete_solo_projects_before_later_transfer_succeeds(self, tmp_path):
        """Solo projects should not be deleted if a later creator-transfer step aborts the user deletion."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        other = db.create_user("other", "secretpw")
        pm.create("solo", "")
        pm.create("shared", "")
        db.add_project_member("solo", target["id"], is_creator=True)
        db.add_project_member("shared", target["id"], is_creator=True)
        db.add_project_member("shared", other["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(db, "transfer_creator", side_effect=RuntimeError("transfer failed")):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        assert pm.get("solo") is not None
        assert any(m["id"] == target["id"] and m["is_creator"] for m in db.list_project_members("solo"))

    def test_delete_user_does_not_partially_transfer_multiple_projects_when_a_later_transfer_fails(self, tmp_path):
        """Creator transfers across multiple projects should not commit partially before user deletion succeeds."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        member_a = db.create_user("member_a", "secretpw")
        member_b = db.create_user("member_b", "secretpw")
        for project_name, member in (("proj-a", member_a), ("proj-b", member_b)):
            pm.create(project_name, "")
            db.add_project_member(project_name, target["id"], is_creator=True)
            db.add_project_member(project_name, member["id"])

        original_transfer = db.transfer_creator

        def flaky_transfer(project_name: str, new_creator_id: int) -> None:
            if project_name == "proj-b":
                raise RuntimeError("transfer failed")
            original_transfer(project_name, new_creator_id)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(db, "transfer_creator", side_effect=flaky_transfer):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        members_a = db.list_project_members("proj-a")
        assert any(m["id"] == target["id"] and m["is_creator"] for m in members_a), members_a

    def test_delete_user_does_not_change_project_ownership_if_final_user_delete_fails(self, tmp_path):
        """Project transfers should not be committed if the final user delete step fails."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        other = db.create_user("other", "secretpw")
        pm.create("proj", "")
        db.add_project_member("proj", target["id"], is_creator=True)
        db.add_project_member("proj", other["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(db, "delete_user", side_effect=RuntimeError("final delete failed")):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == target["id"] and m["is_creator"] for m in members), members

    def test_delete_user_rollback_transfer_failure_does_not_leave_project_transferred(self, tmp_path):
        """A failed rollback transfer after final delete failure must not leave ownership partially moved."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        other = db.create_user("other", "secretpw")
        pm.create("proj", "")
        db.add_project_member("proj", target["id"], is_creator=True)
        db.add_project_member("proj", other["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        real_transfer = db.transfer_creator
        calls = {"n": 0}

        def flaky_transfer(project_name: str, new_creator_id: int) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                real_transfer(project_name, new_creator_id)
                return
            raise RuntimeError("rollback transfer failed")

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(db, "transfer_creator", side_effect=flaky_transfer), \
             patch.object(db, "delete_user", side_effect=RuntimeError("final delete failed")):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        members = db.list_project_members("proj")
        assert any(m["id"] == target["id"] and m["is_creator"] for m in members), members

    def test_delete_user_does_not_partially_delete_multiple_solo_projects_when_later_delete_fails(self, tmp_path):
        """Deleting one solo project should not commit if a later solo-project delete aborts."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        for project_name in ("solo-a", "solo-b"):
            pm.create(project_name, "")
            db.add_project_member(project_name, target["id"], is_creator=True)

        original_stage = pm.stage_delete

        def flaky_stage(project_name: str):
            if project_name == "solo-b":
                raise RuntimeError("stage delete failed")
            return original_stage(project_name)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(pm, "stage_delete", side_effect=flaky_stage):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        assert pm.get("solo-a") is not None
        assert pm.get("solo-b") is not None
        assert any(m["id"] == target["id"] and m["is_creator"] for m in db.list_project_members("solo-a"))
        assert any(m["id"] == target["id"] and m["is_creator"] for m in db.list_project_members("solo-b"))

    def test_delete_user_does_not_delete_solo_projects_if_final_user_delete_fails(self, tmp_path):
        """Solo projects should remain intact if the final DELETE users step fails."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        pm.create("solo", "")
        db.add_project_member("solo", target["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(db, "delete_user", side_effect=RuntimeError("final delete failed")):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        assert pm.get("solo") is not None
        assert any(m["id"] == target["id"] and m["is_creator"] for m in db.list_project_members("solo"))

    def test_delete_user_restores_solo_project_paper_metadata_if_final_delete_fails(self, tmp_path):
        """Solo-project paper metadata should be restored if final user deletion aborts."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        pm.create("solo", "")
        db.add_project_member("solo", target["id"], is_creator=True)
        pm.add_paper("solo", {
            "doi": "10.1234/rollback-meta",
            "title": "Rollback Metadata",
            "year": 2024,
            "journal": "J",
            "authors": ["A"],
            "source": "manual",
        })

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(db, "delete_user", side_effect=RuntimeError("final delete failed")):
            with pytest.raises(RuntimeError):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        assert pm.get("solo") is not None
        papers = pm.get_papers("solo")
        assert any(p["doi"] == "10.1234/rollback-meta" for p in papers), papers

    def test_delete_user_treats_missing_stage_as_failure_and_rolls_back(self, tmp_path):
        """If solo-project staging returns None, user deletion should abort and preserve state."""
        from backend.ingestion.dependencies import reset
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        target = db.create_user("target", "secretpw")
        pm.create("solo", "")
        db.add_project_member("solo", target["id"], is_creator=True)
        pm.add_paper("solo", {
            "doi": "10.1234/stage-none-user",
            "title": "Stage None",
            "year": 2024,
            "journal": "J",
            "authors": ["A"],
            "source": "manual",
        })

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.auth.router.get_auth_db", return_value=db), \
             patch("backend.auth.router.get_project_service", return_value=service), \
             patch.object(pm, "stage_delete", return_value=None):
            with pytest.raises(Exception):
                delete_user(target["id"], {"sub": 999, "username": "admin", "is_admin": True})

        assert db.get_user(target["id"]) is not None
        assert pm.get("solo") is not None
        assert any(m["id"] == target["id"] and m["is_creator"] for m in db.list_project_members("solo"))
        papers = pm.get_papers("solo")
        assert any(p["doi"] == "10.1234/stage-none-user" for p in papers), papers


# ===========================================================================
# 3. /auth/users ENDPOINT — ROLE-BASED RESPONSE
# ===========================================================================

class TestUsersEndpoint:
    @pytest.mark.anyio
    async def test_users_no_auth_401(self, client):
        resp = await client.get("/auth/users")
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_users_regular_user_gets_limited_fields(self, client):
        """Non-admin sees only id and username."""
        token = await _register(client, "regular_lister")
        resp = await client.get("/auth/users", headers=_auth(token))
        assert resp.status_code == 200
        for u in resp.json():
            assert "id" in u
            assert "username" in u
            # should NOT have created_at or is_admin
            assert "created_at" not in u

    @pytest.mark.anyio
    async def test_users_admin_gets_full_fields(self, client):
        """Admin sees full user info including created_at."""
        token = await _admin_token(client)
        resp = await client.get("/auth/users", headers=_auth(token))
        assert resp.status_code == 200
        users = resp.json()
        assert len(users) > 0
        # Admin response includes created_at
        assert "created_at" in users[0]


# ===========================================================================
# 4. OPTIONAL AUTH (get_optional_user) EDGE CASES
# ===========================================================================

class TestOptionalAuth:
    @pytest.mark.anyio
    async def test_papers_anonymous_gets_core_only(self, client):
        """Anonymous GET /papers returns core papers (no 401)."""
        resp = await client.get("/papers")
        assert resp.status_code == 200

    @pytest.mark.anyio
    async def test_papers_invalid_token_treated_as_anonymous(self, client):
        """Invalid token on optional-auth endpoint should degrade to anonymous."""
        resp = await client.get("/papers", headers=_auth("bad.token.here"))
        # get_optional_user returns None on invalid token, so we get core papers
        assert resp.status_code == 200

    @pytest.mark.anyio
    async def test_query_anonymous_no_project_ok(self, client):
        """Anonymous query without project scope should succeed (core search)."""
        resp = await client.post("/query", json={"question": "test?"})
        # Should work (may return "No relevant papers found." but not 401)
        assert resp.status_code == 200

    @pytest.mark.anyio
    async def test_query_anonymous_with_project_401(self, client):
        """Anonymous query with project scope must be rejected."""
        resp = await client.post("/query", json={"question": "test?", "project": "secret"})
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_query_non_member_with_project_403(self, client):
        """Authenticated non-member querying a project must get 403."""
        owner = await _register(client, "q_owner")
        outsider = await _register(client, "q_outsider")
        await client.post("/projects", json={"name": "q_proj"}, headers=_auth(owner))
        resp = await client.post(
            "/query",
            json={"question": "test?", "project": "q_proj"},
            headers=_auth(outsider),
        )
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_query_feedback_loop_enforces_core_only(self, client):
        """Non-admin unscoped query must pass core_only=True to the feedback loop's retrieve calls,
        even when the request sends core_only=False."""
        from unittest.mock import patch, MagicMock
        from backend.models import SearchResult

        result = SearchResult(
            text="chunk",
            metadata={"paper_id": "p1", "chunk_index": 0, "paper_authors": "A, 2023",
                       "section_path": "Intro", "paper_title": "T"},
            score=0.9,
        )

        captured_feedback_kwargs = {}

        def spy_feedback_loop(question, answer, results, **kwargs):
            captured_feedback_kwargs.update(kwargs)
            return answer, results

        mock_llm_response = MagicMock()
        mock_llm_response.content = [MagicMock(text="answer [A, 2023]")]

        token = await _register(client, "fb_user")
        with patch("backend.retrieval.router.retrieve", return_value=[result]), \
             patch("backend.retrieval.router.generate_answer", return_value="answer [A, 2023]"), \
             patch("backend.retrieval.router.self_feedback_loop", side_effect=spy_feedback_loop) as mock_fb, \
             patch("backend.retrieval.router.verify_citations", return_value="answer [A, 2023]"):
            resp = await client.post(
                "/query",
                json={"question": "test?", "core_only": False},
                headers=_auth(token),
            )

        assert resp.status_code == 200
        mock_fb.assert_called_once()
        assert captured_feedback_kwargs["core_only"] is True, \
            f"feedback loop received core_only={captured_feedback_kwargs['core_only']}, expected True"


# ===========================================================================
# 5. PROJECT ACCESS CONTROL EDGE CASES
# ===========================================================================

class TestProjectAccessEdges:
    @pytest.mark.anyio
    async def test_member_cannot_delete_project(self, client):
        """A regular member (not creator) cannot delete the project."""
        owner = await _register(client, "pdel_owner")
        member = await _register(client, "pdel_member")
        await client.post("/projects", json={"name": "pdel_proj"}, headers=_auth(owner))
        await client.post("/projects/pdel_proj/members", json={"username": "pdel_member"}, headers=_auth(owner))
        resp = await client.delete("/projects/pdel_proj", headers=_auth(member))
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_member_cannot_add_other_members(self, client):
        """A regular member cannot add new members — only creator/admin can."""
        owner = await _register(client, "madd_owner")
        member_token = await _register(client, "madd_member")
        await _register(client, "madd_target")
        await client.post("/projects", json={"name": "madd_proj"}, headers=_auth(owner))
        await client.post("/projects/madd_proj/members", json={"username": "madd_member"}, headers=_auth(owner))
        resp = await client.post(
            "/projects/madd_proj/members",
            json={"username": "madd_target"},
            headers=_auth(member_token),
        )
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_member_cannot_remove_other_members(self, client):
        """A regular member cannot remove another member."""
        owner = await _register(client, "mrem_owner")
        member = await _register(client, "mrem_member")
        await _register(client, "mrem_victim")
        await client.post("/projects", json={"name": "mrem_proj"}, headers=_auth(owner))
        await client.post("/projects/mrem_proj/members", json={"username": "mrem_member"}, headers=_auth(owner))
        await client.post("/projects/mrem_proj/members", json={"username": "mrem_victim"}, headers=_auth(owner))
        # Get victim's user_id
        members = (await client.get("/projects/mrem_proj/members", headers=_auth(owner))).json()
        victim_id = next(m["id"] for m in members if m["username"] == "mrem_victim")
        resp = await client.delete(f"/projects/mrem_proj/members/{victim_id}", headers=_auth(member))
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_add_nonexistent_user_to_project(self, client):
        """Adding a user that doesn't exist should 404."""
        owner = await _register(client, "aneu_owner")
        await client.post("/projects", json={"name": "aneu_proj"}, headers=_auth(owner))
        resp = await client.post(
            "/projects/aneu_proj/members",
            json={"username": "no_such_user"},
            headers=_auth(owner),
        )
        assert resp.status_code == 404

    @pytest.mark.anyio
    async def test_add_duplicate_member_409(self, client):
        """Adding someone who is already a member should 409."""
        owner = await _register(client, "adup_owner")
        await _register(client, "adup_member")
        await client.post("/projects", json={"name": "adup_proj"}, headers=_auth(owner))
        await client.post("/projects/adup_proj/members", json={"username": "adup_member"}, headers=_auth(owner))
        resp = await client.post(
            "/projects/adup_proj/members",
            json={"username": "adup_member"},
            headers=_auth(owner),
        )
        assert resp.status_code == 409

    @pytest.mark.anyio
    async def test_admin_can_add_member_to_any_project(self, client):
        """Admin can add members even to projects they didn't create."""
        owner = await _register(client, "aadm_owner")
        await _register(client, "aadm_target")
        await client.post("/projects", json={"name": "aadm_proj"}, headers=_auth(owner))
        admin = await _admin_token(client)
        resp = await client.post(
            "/projects/aadm_proj/members",
            json={"username": "aadm_target"},
            headers=_auth(admin),
        )
        assert resp.status_code == 200

    @pytest.mark.anyio
    async def test_admin_can_remove_member_from_any_project(self, client):
        """Admin can remove members from any project."""
        owner = await _register(client, "ardm_owner")
        await _register(client, "ardm_member")
        await client.post("/projects", json={"name": "ardm_proj"}, headers=_auth(owner))
        await client.post("/projects/ardm_proj/members", json={"username": "ardm_member"}, headers=_auth(owner))
        admin = await _admin_token(client)
        members = (await client.get("/projects/ardm_proj/members", headers=_auth(admin))).json()
        member_id = next(m["id"] for m in members if m["username"] == "ardm_member")
        resp = await client.delete(f"/projects/ardm_proj/members/{member_id}", headers=_auth(admin))
        assert resp.status_code == 200

    @pytest.mark.anyio
    async def test_admin_can_list_members_of_any_project(self, client):
        """Admin can view members even for projects they aren't in."""
        owner = await _register(client, "alm_owner")
        await client.post("/projects", json={"name": "alm_proj"}, headers=_auth(owner))
        admin = await _admin_token(client)
        resp = await client.get("/projects/alm_proj/members", headers=_auth(admin))
        assert resp.status_code == 200

    @pytest.mark.anyio
    async def test_papers_nonmember_project_scope_403(self, client):
        """GET /papers?project=X as a non-member should 403."""
        owner = await _register(client, "pnm_owner")
        outsider = await _register(client, "pnm_outsider")
        await client.post("/projects", json={"name": "pnm_proj"}, headers=_auth(owner))
        resp = await client.get("/papers?project=pnm_proj", headers=_auth(outsider))
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_query_nonexistent_project_admin_404(self, tmp_path):
        """Admin querying a mistyped project name should get 404, not a normal response."""
        db = AuthDB(tmp_path / "query-admin.db")
        admin = db.create_user("admin", "pw")
        db.seed_admin("admin", "pw")

        with patch("backend.retrieval.router.get_auth_db", return_value=db), \
             patch("backend.retrieval.router.retrieve", return_value=[]), \
             patch("backend.retrieval.router.generate_answer", return_value="x"), \
             patch("backend.retrieval.router.self_feedback_loop", return_value=("x", [])), \
             patch("backend.retrieval.router.verify_citations", return_value="x"):
            with pytest.raises(HTTPException) as excinfo:
                await query(
                    QueryRequest(question="test?", project="ghost"),
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404

    @pytest.mark.anyio
    async def test_query_nonexistent_project_member_404(self, tmp_path):
        """Non-admins should also get 404 for a nonexistent project, before membership logic."""
        db = AuthDB(tmp_path / "query-member.db")
        member = db.create_user("ghost_query_user", "pw")

        with patch("backend.retrieval.router.get_auth_db", return_value=db), \
             patch("backend.retrieval.router.retrieve", return_value=[]), \
             patch("backend.retrieval.router.generate_answer", return_value="x"), \
             patch("backend.retrieval.router.self_feedback_loop", return_value=("x", [])), \
             patch("backend.retrieval.router.verify_citations", return_value="x"):
            with pytest.raises(HTTPException) as excinfo:
                await query(
                    QueryRequest(question="test?", project="ghost"),
                    user={"sub": member["id"], "username": "ghost_query_user", "is_admin": False},
                )

        assert excinfo.value.status_code == 404


# ===========================================================================
# 6. UPLOAD AUTH EDGE CASES
# ===========================================================================

class TestUploadAuth:
    @pytest.mark.anyio
    async def test_upload_no_auth_401(self, client):
        """Upload without auth should 401."""
        resp = await client.post("/papers", files={"file": ("test.pdf", b"fake", "application/pdf")})
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_upload_core_non_admin_403(self, client):
        """Non-admin uploading with core=true should 403."""
        token = await _register(client, "ulc_user")
        resp = await client.post(
            "/papers?core=true",
            files={"file": ("test.pdf", b"fake", "application/pdf")},
            headers=_auth(token),
        )
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_upload_project_non_member_403(self, client):
        """Non-member uploading to a project should 403."""
        owner = await _register(client, "ulp_owner")
        outsider = await _register(client, "ulp_outsider")
        await client.post("/projects", json={"name": "ulp_proj"}, headers=_auth(owner))
        resp = await client.post(
            "/papers?project=ulp_proj",
            files={"file": ("test.pdf", b"fake", "application/pdf")},
            headers=_auth(outsider),
        )
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_doi_add_no_auth_401(self, client):
        """POST /papers/doi without auth should 401."""
        resp = await client.post("/papers/doi", json={"doi": "10.1234/test"})
        assert resp.status_code == 401

    @pytest.mark.anyio
    async def test_doi_add_core_non_admin_403(self, client):
        """Non-admin DOI add with core=true should 403."""
        token = await _register(client, "dlc_user")
        resp = await client.post(
            "/papers/doi",
            json={"doi": "10.1234/test", "core": True},
            headers=_auth(token),
        )
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_doi_add_project_non_member_403(self, client):
        """Non-member DOI add to project should 403."""
        owner = await _register(client, "dlp_owner")
        outsider = await _register(client, "dlp_outsider")
        await client.post("/projects", json={"name": "dlp_proj"}, headers=_auth(owner))
        resp = await client.post(
            "/papers/doi",
            json={"doi": "10.1234/test", "project": "dlp_proj"},
            headers=_auth(outsider),
        )
        assert resp.status_code == 403


# ===========================================================================
# 7. DATABASE EDGE CASES
# ===========================================================================

class TestDatabaseEdges:
    def test_authenticate_empty_password(self, db):
        """Empty password should still work with bcrypt (hash of empty string)."""
        db.create_user("emptypass", "")
        user = db.authenticate("emptypass", "")
        assert user is not None
        assert user["username"] == "emptypass"

    def test_authenticate_empty_password_wrong(self, db):
        """Wrong password for user with empty password should fail."""
        db.create_user("emptypass2", "")
        assert db.authenticate("emptypass2", "something") is None

    def test_get_user_nonexistent_id(self, db):
        assert db.get_user(99999) is None

    def test_get_user_by_username_nonexistent(self, db):
        assert db.get_user_by_username("nobody") is None

    def test_remove_nonexistent_member_raises(self, db):
        """Removing a non-member should raise ValueError."""
        db.create_user("ghost-rm", "pw")
        with pytest.raises(ValueError):
            db.remove_project_member("no-proj", 999)

    def test_list_members_empty_project(self, db):
        """Listing members of a project with no members returns []."""
        assert db.list_project_members("nonexistent-proj") == []

    def test_get_user_projects_no_memberships(self, db):
        user = db.create_user("loner", "pw")
        assert db.get_user_projects(user["id"]) == []

    def test_is_project_creator_when_not_member(self, db):
        user = db.create_user("notcreator", "pw")
        assert db.is_project_creator("some-proj", user["id"]) is False

    def test_seed_admin_upgrades_regular_user(self, db):
        """If a regular user exists with the admin username, seed_admin upgrades them."""
        db.create_user("admin", "oldpw")
        user = db.get_user_by_username("admin")
        assert user["is_admin"] is False

        db.seed_admin("admin", "newpw")
        user = db.authenticate("admin", "newpw")
        assert user is not None
        assert user["is_admin"] is True

    def test_delete_project_members_idempotent(self, db):
        """Deleting members of a project with no members should not raise."""
        db.delete_project_members("empty-proj")  # no-op

    def test_list_all_users_ordered_by_id(self, db):
        db.create_user("zeta", "pw")
        db.create_user("alpha", "pw")
        users = db.list_all_users()
        ids = [u["id"] for u in users]
        assert ids == sorted(ids)

    def test_password_hash_not_in_user_response(self, db):
        """create_user must never include password_hash in the returned dict."""
        user = db.create_user("nohash", "pw")
        assert "password_hash" not in user


# ===========================================================================
# 8. CROSS-USER / PRIVILEGE ESCALATION SCENARIOS
# ===========================================================================

class TestPrivilegeEscalation:
    @pytest.mark.anyio
    async def test_user_a_token_cannot_modify_user_b_project(self, client):
        """User A's token should not let them delete User B's project."""
        owner = await _register(client, "pe_owner")
        attacker = await _register(client, "pe_attacker")
        await client.post("/projects", json={"name": "pe_proj"}, headers=_auth(owner))
        resp = await client.delete("/projects/pe_proj", headers=_auth(attacker))
        assert resp.status_code == 403

    @pytest.mark.anyio
    async def test_member_cannot_elevate_to_admin_via_re_register(self, client):
        """Cannot re-register an existing username to get a new token."""
        await _register(client, "rereg1")
        code = await _make_invite(client)
        resp = await client.post("/auth/register", json={"username": "rereg1", "password": "testpw", "invite_code": code})
        assert resp.status_code == 409

    @pytest.mark.anyio
    async def test_regular_user_me_is_admin_false(self, client):
        """Verify /me always reflects actual role, not a fabricated token."""
        token = await _register(client, "mecheck")
        resp = await client.get("/auth/me", headers=_auth(token))
        assert resp.json()["is_admin"] is False

    @pytest.mark.anyio
    async def test_creator_sees_own_project_after_another_user_creates_one(self, client):
        """User A creates project X, User B creates project Y.
        User A should see only X, User B only Y."""
        a = await _register(client, "iso_a")
        b = await _register(client, "iso_b")
        await client.post("/projects", json={"name": "proj_a"}, headers=_auth(a))
        await client.post("/projects", json={"name": "proj_b"}, headers=_auth(b))

        resp_a = await client.get("/projects", headers=_auth(a))
        names_a = {p["name"] for p in resp_a.json()}
        resp_b = await client.get("/projects", headers=_auth(b))
        names_b = {p["name"] for p in resp_b.json()}

        assert "proj_a" in names_a
        assert "proj_b" not in names_a
        assert "proj_b" in names_b
        assert "proj_a" not in names_b

    @pytest.mark.anyio
    async def test_added_member_can_see_project(self, client):
        """After being added as a member, user can see the project."""
        owner = await _register(client, "see_owner")
        member = await _register(client, "see_member")
        await client.post("/projects", json={"name": "see_proj"}, headers=_auth(owner))
        # Before addition
        resp = await client.get("/projects", headers=_auth(member))
        assert "see_proj" not in {p["name"] for p in resp.json()}
        # Add member
        await client.post("/projects/see_proj/members", json={"username": "see_member"}, headers=_auth(owner))
        # After addition
        resp = await client.get("/projects", headers=_auth(member))
        assert "see_proj" in {p["name"] for p in resp.json()}

    @pytest.mark.anyio
    async def test_removed_member_loses_project_visibility(self, client):
        """After being removed, user can no longer see the project."""
        owner = await _register(client, "rev_owner")
        member = await _register(client, "rev_member")
        await client.post("/projects", json={"name": "rev_proj"}, headers=_auth(owner))
        await client.post("/projects/rev_proj/members", json={"username": "rev_member"}, headers=_auth(owner))
        # Verify access
        resp = await client.get("/projects", headers=_auth(member))
        assert "rev_proj" in {p["name"] for p in resp.json()}
        # Remove member
        members = (await client.get("/projects/rev_proj/members", headers=_auth(owner))).json()
        member_id = next(m["id"] for m in members if m["username"] == "rev_member")
        await client.delete(f"/projects/rev_proj/members/{member_id}", headers=_auth(owner))
        # Verify revoked
        resp = await client.get("/projects", headers=_auth(member))
        assert "rev_proj" not in {p["name"] for p in resp.json()}


class TestRegisterRollback:
    def test_register_rolls_back_created_user_when_invite_validation_errors(self):
        class FakeDB:
            def __init__(self):
                self.created = []
                self.deleted = []

            def create_user(self, username, password):
                self.created.append((username, password))
                return {"id": 7, "username": username, "is_admin": False, "created_at": "now"}

            def validate_and_use_invite_code(self, code, user_id):
                raise RuntimeError("invite db boom")

            def delete_user(self, user_id):
                self.deleted.append(user_id)

        db = FakeDB()
        with patch("backend.auth.router.get_auth_db", return_value=db):
            with pytest.raises(RuntimeError):
                register.__wrapped__(
                    RegisterRequest(username="alice", password="secret1", invite_code="INVITE"),
                    request=MagicMock(),
                )

        assert db.created == [("alice", "secret1")]
        assert db.deleted == [7]

    def test_register_invalid_invite_does_not_mask_rollback_failure_as_normal_400(self):
        class FakeDB:
            def __init__(self):
                self.users = {}
                self.delete_attempts = []

            def create_user(self, username, password):
                self.users[7] = {"id": 7, "username": username, "is_admin": False, "created_at": "now"}
                return self.users[7]

            def validate_and_use_invite_code(self, code, user_id):
                return False

            def delete_user(self, user_id):
                self.delete_attempts.append(user_id)
                raise RuntimeError("delete failed")

        db = FakeDB()
        with patch("backend.auth.router.get_auth_db", return_value=db):
            with pytest.raises(Exception) as excinfo:
                register.__wrapped__(
                    RegisterRequest(username="alice", password="secret1", invite_code="BAD"),
                    request=MagicMock(),
                )

        # A failed rollback must not be reported as an ordinary invalid-invite 400.
        assert not (
            isinstance(excinfo.value, HTTPException) and excinfo.value.status_code == 400
        ), excinfo.value
        assert db.delete_attempts == [7]
        assert 7 in db.users

    def test_register_invite_validation_exception_does_not_mask_rollback_failure(self):
        class FakeDB:
            def __init__(self):
                self.users = {}
                self.delete_attempts = []

            def create_user(self, username, password):
                self.users[7] = {"id": 7, "username": username, "is_admin": False, "created_at": "now"}
                return self.users[7]

            def validate_and_use_invite_code(self, code, user_id):
                raise RuntimeError("invite db boom")

            def delete_user(self, user_id):
                self.delete_attempts.append(user_id)
                raise RuntimeError("delete failed")

        db = FakeDB()
        with patch("backend.auth.router.get_auth_db", return_value=db):
            with pytest.raises(Exception) as excinfo:
                register.__wrapped__(
                    RegisterRequest(username="alice", password="secret1", invite_code="INVITE"),
                    request=MagicMock(),
                )

        assert isinstance(excinfo.value, HTTPException), excinfo.value
        assert excinfo.value.status_code == 500
        assert db.delete_attempts == [7]
        assert 7 in db.users
