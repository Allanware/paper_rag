from __future__ import annotations

from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from backend.auth.database import AuthDB
from backend.ingestion.dependencies import get_auth_db, get_catalog, get_ingestion_log, get_project_manager, reset
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import DoiRequest, add_by_doi, upload_pdf
from backend.paper_service import PaperService
from backend.project_service import ProjectLifecycleService
from backend.management.router import (
    AddMemberRequest,
    CreateProjectRequest,
    TransferCreatorRequest,
    add_member,
    create_project,
    delete_project,
    list_papers,
    list_members,
    remove_member,
    transfer_creator,
)


def _parsed(doi: str, title: str) -> ParsedDocument:
    return ParsedDocument(
        title=title,
        sections=[{"text": "Body text", "section_path": "Body", "chunk_type": "text"}],
        metadata={"doi": doi},
    )


class TestProjectRegressions:
    def test_project_manager_create_cleans_up_directory_if_config_write_fails(self, tmp_path):
        """A failed config write should not leave an orphaned project directory behind."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))

        with patch("pathlib.Path.write_text", side_effect=OSError("disk full")):
            with pytest.raises(OSError):
                pm.create("orphan", "")

        assert pm.get("orphan") is None
        assert not (tmp_path / "projects" / "orphan").exists()

    @pytest.mark.anyio
    async def test_remove_creator_transfer_failure_does_not_strip_creator_first(self, tmp_path):
        """Creator removal should not leave the project creatorless if reassignment fails."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        db.add_project_member("proj", member["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "transfer_creator", side_effect=RuntimeError("transfer failed")):
            with pytest.raises(RuntimeError):
                await remove_member(
                    "proj",
                    creator["id"],
                    None,
                    user={"sub": 999, "username": "admin", "is_admin": True},
                )

        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members

    @pytest.mark.anyio
    async def test_remove_last_creator_does_not_leave_project_creatorless_if_delete_fails(self, tmp_path):
        """Deleting the last creator/member should not remove them before project deletion succeeds."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(pm, "stage_delete", side_effect=RuntimeError("stage delete failed")):
            with pytest.raises(RuntimeError):
                await remove_member(
                    "proj",
                    creator["id"],
                    None,
                    user={"sub": 999, "username": "admin", "is_admin": True},
                )

        assert pm.get("proj") is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members

    @pytest.mark.anyio
    async def test_remove_member_rejects_user_who_is_not_in_project(self, tmp_path):
        """Member removal should not report success for a user who was never in the project."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        outsider = db.create_user("outsider", "secretpw")

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=pm), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch.object(db, "is_project_creator", return_value=False):
            with pytest.raises(HTTPException) as excinfo:
                await remove_member(
                    "proj",
                    outsider["id"],
                    None,
                    user={"sub": 999, "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404
        assert "member" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_remove_creator_rejects_invalid_requested_new_creator(self, tmp_path):
        """If new_creator_id is provided for creator removal, it should be honored or rejected."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        db.add_project_member("proj", member["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service):
            with pytest.raises(HTTPException) as excinfo:
                await remove_member(
                    "proj",
                    creator["id"],
                    999999,
                    user={"sub": 999, "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 400
        assert "new creator" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_transfer_creator_stale_target_member_returns_controlled_http_error(self, tmp_path):
        """If the chosen new creator vanishes after precheck, the route should not leak raw ValueError."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        db.add_project_member("proj", member["id"])

        mock_ps = MagicMock()
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "transfer_creator", side_effect=ValueError("target vanished")):
            with pytest.raises(HTTPException) as excinfo:
                await transfer_creator(
                    "proj",
                    TransferCreatorRequest(new_creator_id=member["id"]),
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert excinfo.value.status_code in {400, 409}

    @pytest.mark.anyio
    async def test_remove_creator_stale_target_member_returns_controlled_http_error(self, tmp_path):
        """Creator removal should not leak raw ValueError if the chosen replacement vanishes."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        db.add_project_member("proj", member["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "transfer_creator", side_effect=ValueError("target vanished")):
            with pytest.raises(HTTPException) as excinfo:
                await remove_member(
                    "proj",
                    creator["id"],
                    member["id"],
                    user={"sub": 999, "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code in {400, 409}

    @pytest.mark.anyio
    async def test_remove_member_stale_noncreator_target_does_not_false_succeed(self, tmp_path):
        """If the target vanishes after the router precheck, the endpoint should not report success."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        # Intentionally do not add `member`; we'll fake the router precheck.

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        original_is_creator = db.is_project_creator

        def fake_is_project_member(project_name, user_id):
            if project_name == "proj" and user_id == member["id"]:
                return True
            return db.is_project_member(project_name, user_id)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "is_project_creator", side_effect=lambda project_name, user_id: original_is_creator(project_name, user_id)), \
             patch.object(db, "is_project_member", side_effect=fake_is_project_member):
            with pytest.raises(HTTPException) as excinfo:
                await remove_member(
                    "proj",
                    member["id"],
                    None,
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert excinfo.value.status_code in {404, 409}

    @pytest.mark.anyio
    async def test_transfer_creator_commits_ownership_even_if_leave_fails(self, tmp_path):
        """Transfer commits ownership even if caller removal fails.
        Old creator stays as non-creator member; warning returned."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        db.add_project_member("proj", member["id"])

        mock_ps = MagicMock()
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "remove_project_member", side_effect=RuntimeError("leave failed")):
            result = await transfer_creator(
                "proj",
                TransferCreatorRequest(new_creator_id=member["id"]),
                user={"sub": creator["id"], "username": "creator", "is_admin": False},
            )

        assert "warning" in result
        members = db.list_project_members("proj")
        assert any(m["id"] == member["id"] and m["is_creator"] for m in members), members
        assert any(m["id"] == creator["id"] for m in members), members

    @pytest.mark.anyio
    async def test_remove_creator_commits_ownership_even_if_leave_fails(self, tmp_path):
        """Admin creator-removal commits ownership even if removing the old creator fails.
        Old creator stays as non-creator member; warning returned."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        db.add_project_member("proj", member["id"])

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "remove_project_member", side_effect=RuntimeError("leave failed")):
            result = await remove_member(
                "proj",
                creator["id"],
                member["id"],
                user={"sub": 999, "username": "admin", "is_admin": True},
            )

        assert "warning" in result
        members = db.list_project_members("proj")
        assert any(m["id"] == member["id"] and m["is_creator"] for m in members), members
        assert any(m["id"] == creator["id"] for m in members), members

    @pytest.mark.anyio
    async def test_delete_project_does_not_drop_project_before_membership_cleanup_succeeds(self, tmp_path):
        """Project deletion should not remove the project directory before membership cleanup succeeds."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "delete_project_members", side_effect=RuntimeError("member cleanup failed")):
            with pytest.raises(RuntimeError):
                await delete_project(
                    "proj",
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert pm.get("proj") is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members

    @pytest.mark.anyio
    async def test_delete_project_does_not_delete_memberships_before_project_delete_succeeds(self, tmp_path):
        """Project deletion should not clear memberships if the filesystem staging aborts."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(pm, "stage_delete", side_effect=RuntimeError("stage delete failed")):
            with pytest.raises(RuntimeError):
                await delete_project(
                    "proj",
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert pm.get("proj") is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members

    @pytest.mark.anyio
    async def test_remove_last_creator_does_not_drop_project_before_membership_cleanup_succeeds(self, tmp_path):
        """Last-member removal should not delete the project before membership cleanup succeeds."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(db, "delete_project_members", side_effect=RuntimeError("member cleanup failed")):
            with pytest.raises(RuntimeError):
                await remove_member(
                    "proj",
                    creator["id"],
                    None,
                    user={"sub": 999, "username": "admin", "is_admin": True},
                )

        assert pm.get("proj") is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members

    @pytest.mark.anyio
    async def test_remove_last_creator_does_not_delete_memberships_before_project_delete_succeeds(self, tmp_path):
        """Last-member removal should not clear memberships if project staging aborts."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(pm, "stage_delete", side_effect=RuntimeError("stage delete failed")):
            with pytest.raises(RuntimeError):
                await remove_member(
                    "proj",
                    creator["id"],
                    None,
                    user={"sub": 999, "username": "admin", "is_admin": True},
                )

        assert pm.get("proj") is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members

    @pytest.mark.anyio
    async def test_create_project_rolls_back_if_creator_membership_insert_fails(self, tmp_path):
        """Project creation must not leave an orphaned project on partial failure."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        creator = db.create_user("creator", "secretpw")

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=pm), \
             patch.object(db, "add_project_member", side_effect=RuntimeError("db blew up")):
            with pytest.raises(Exception):
                await create_project(
                    CreateProjectRequest(name="orphan", description="test"),
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert pm.get("orphan") is None
        assert db.list_project_members("orphan") == []

    @pytest.mark.anyio
    async def test_delete_project_treats_missing_stage_as_failure_and_rolls_back(self, tmp_path):
        """If stage_delete returns None, project deletion should abort and preserve state."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        pm.add_paper("proj", {
            "doi": "10.1234/stage-none-project",
            "title": "Stage None",
            "year": 2024,
            "journal": "J",
            "authors": ["A"],
            "source": "manual",
        })

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(pm, "stage_delete", return_value=None):
            with pytest.raises(Exception):
                await delete_project(
                    "proj",
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert pm.get("proj") is not None
        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members
        papers = pm.get_papers("proj")
        assert any(p["doi"] == "10.1234/stage-none-project" for p in papers), papers

    @pytest.mark.anyio
    async def test_delete_project_commit_failure_does_not_leave_project_visible_in_listings(self, tmp_path):
        """A failed staged-delete commit should not leave a ghost project visible in list_all."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(pm, "commit_delete", side_effect=RuntimeError("commit failed")):
            result = await delete_project(
                "proj",
                user={"sub": creator["id"], "username": "creator", "is_admin": False},
            )

        assert result["deleted"] is True
        assert pm.get("proj") is None
        assert pm.list_all() == []

    @pytest.mark.anyio
    async def test_delete_project_rollback_delete_failure_does_not_leave_hidden_tombstone_with_live_members(self, tmp_path):
        """A rollback failure must not leave the project hidden under .deleting-* while members are restored."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "")
        creator = db.create_user("creator", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)

        mock_ps = MagicMock()
        mock_ps.cleanup_project_papers.return_value = 0
        service = ProjectLifecycleService(db=db, pm=pm, paper_service=mock_ps)

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router._require_project_exists", return_value=None), \
             patch("backend.management.router.get_project_service", return_value=service), \
             patch.object(pm, "delete_papers_metadata", side_effect=RuntimeError("metadata failed")), \
             patch.object(pm, "rollback_delete", side_effect=RuntimeError("rename back failed")):
            with pytest.raises(RuntimeError):
                await delete_project(
                    "proj",
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert pm.get("proj") is not None
        assert pm.list_all()
        assert not list((tmp_path / "projects").glob(".deleting-proj"))

    def test_create_rejects_project_name_while_staged_delete_exists(self, tmp_path):
        """A .deleting-name directory should block creating a second project with the same name."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj", "old")
        staged = pm.stage_delete("proj")
        assert staged is not None

        with pytest.raises(ValueError):
            pm.create("proj", "new")

    @pytest.mark.anyio
    async def test_creator_cannot_transfer_project_to_self(self, tmp_path):
        """Self-transfer must be rejected so the project cannot end up creatorless."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        reset()
        db = AuthDB(tmp_path / "users.db")
        pm = ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / "meta.db"))
        pm.create("proj")
        creator = db.create_user("creator", "secretpw")
        member = db.create_user("member", "secretpw")
        db.add_project_member("proj", creator["id"], is_creator=True)
        db.add_project_member("proj", member["id"])

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=pm):
            with pytest.raises(HTTPException) as excinfo:
                await transfer_creator(
                    "proj",
                    TransferCreatorRequest(new_creator_id=creator["id"]),
                    user={"sub": creator["id"], "username": "creator", "is_admin": False},
                )

        assert excinfo.value.status_code == 400
        members = db.list_project_members("proj")
        assert any(m["id"] == creator["id"] and m["is_creator"] for m in members), members

    @pytest.mark.anyio
    async def test_add_member_rejects_nonexistent_project(self, tmp_path):
        """Membership must not be creatable for a project that does not exist."""
        reset()
        db = AuthDB(tmp_path / "users.db")
        admin = db.create_user("admin", "secretpw")
        member = db.create_user("member", "secretpw")
        db.seed_admin("admin", "secretpw")

        with patch("backend.management.router.get_auth_db", return_value=db):
            with pytest.raises(HTTPException) as excinfo:
                await add_member(
                    "ghost",
                    AddMemberRequest(username="member"),
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code in {400, 404}
        assert "project" in excinfo.value.detail.lower()
        assert db.list_project_members("ghost") == []

    @pytest.mark.anyio
    async def test_doi_ingest_rejects_nonexistent_project(self, tmp_path):
        """DOI ingest must not create a hidden paper scope for a nonexistent project."""
        reset()
        pdf = tmp_path / "ghost.pdf"
        pdf.write_bytes(b"%PDF-fake")

        mock_store = MagicMock()
        mock_store.find_paper_by_doi.return_value = None
        mock_store.add_chunks.return_value = ["chunk-1"]

        service = PaperService(
            store=mock_store, log=get_ingestion_log(), catalog=get_catalog(),
            pm=get_project_manager(), auth_db=get_auth_db(),
        )
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
             patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.paper_service.parse_pdf", return_value=_parsed("10.1234/ghost", "Ghost Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": "10.1234/ghost",
                     "title": "Ghost Paper",
                     "authors": ["Ghost A"],
                     "year": 2025,
                     "journal": "J",
                 },
             ):
            with pytest.raises(HTTPException) as excinfo:
                await add_by_doi(
                    DoiRequest(doi="10.1234/ghost", project="ghost"),
                    user={"sub": 1, "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code in {400, 404}
        assert "project" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_doi_ingest_non_admin_gets_404_for_nonexistent_project_before_membership_check(self, tmp_path):
        """Non-admin DOI ingest should 404 on a nonexistent project, not 403 for missing membership."""
        reset()
        db = MagicMock()
        db.is_project_member.return_value = False
        pm = MagicMock()
        pm.get.return_value = None

        service = PaperService(store=MagicMock(), log=MagicMock(), catalog=MagicMock(), pm=pm, auth_db=db)
        with patch("backend.ingestion.router.get_paper_service", return_value=service):
            with pytest.raises(HTTPException) as excinfo:
                await add_by_doi(
                    DoiRequest(doi="10.1234/ghost", project="ghost"),
                    user={"sub": 1, "username": "member", "is_admin": False},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_upload_non_admin_gets_404_for_nonexistent_project_before_membership_check(self, tmp_path):
        """Non-admin PDF upload should 404 on a nonexistent project, not 403 for missing membership."""
        reset()
        file = UploadFile(filename="paper.pdf", file=BytesIO(b"%PDF-fake"))
        db = MagicMock()
        db.is_project_member.return_value = False
        pm = MagicMock()
        pm.get.return_value = None

        service = PaperService(store=MagicMock(), log=MagicMock(), catalog=MagicMock(), pm=pm, auth_db=db)
        with patch("backend.ingestion.router.get_paper_service", return_value=service):
            with pytest.raises(HTTPException) as excinfo:
                await upload_pdf(
                    file=file,
                    project="ghost",
                    core=False,
                    force=False,
                    user={"sub": 1, "username": "member", "is_admin": False},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_list_members_rejects_nonexistent_project(self, tmp_path):
        reset()
        db = AuthDB(tmp_path / "users.db")
        admin = db.create_user("admin", "secretpw")
        db.seed_admin("admin", "secretpw")

        with patch("backend.management.router.get_auth_db", return_value=db):
            with pytest.raises(HTTPException) as excinfo:
                await list_members(
                    "ghost",
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_remove_member_rejects_nonexistent_project(self, tmp_path):
        reset()
        db = AuthDB(tmp_path / "users.db")
        admin = db.create_user("admin", "secretpw")
        db.seed_admin("admin", "secretpw")

        with patch("backend.management.router.get_auth_db", return_value=db):
            with pytest.raises(HTTPException) as excinfo:
                await remove_member(
                    "ghost",
                    999,
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_delete_project_rejects_nonexistent_project(self, tmp_path):
        reset()
        db = AuthDB(tmp_path / "users.db")
        admin = db.create_user("admin", "secretpw")
        db.seed_admin("admin", "secretpw")
        mock_pm = MagicMock()
        mock_pm.get.return_value = None

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=mock_pm):
            with pytest.raises(HTTPException) as excinfo:
                await delete_project(
                    "ghost",
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_list_papers_rejects_nonexistent_project_for_admin(self, tmp_path):
        reset()
        db = AuthDB(tmp_path / "users.db")
        admin = db.create_user("admin", "secretpw")
        db.seed_admin("admin", "secretpw")
        mock_pm = MagicMock()
        mock_pm.get.return_value = None

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=mock_pm):
            with pytest.raises(HTTPException) as excinfo:
                await list_papers(
                    project="ghost",
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_list_papers_rejects_nonexistent_project_before_membership_check(self, tmp_path):
        reset()
        db = AuthDB(tmp_path / "users.db")
        user = db.create_user("member", "secretpw")
        mock_pm = MagicMock()
        mock_pm.get.return_value = None

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=mock_pm):
            with pytest.raises(HTTPException) as excinfo:
                await list_papers(
                    project="ghost",
                    user={"sub": user["id"], "username": "member", "is_admin": False},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()
