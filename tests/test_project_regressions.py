from __future__ import annotations

from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from backend.auth.database import AuthDB
from backend.ingestion.dependencies import get_auth_db, get_catalog, get_ingestion_log, get_project_manager, reset
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import add_by_doi, upload_pdf
from backend.paper_service import PaperService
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
                    {"doi": "10.1234/ghost", "project": "ghost"},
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
                    {"doi": "10.1234/ghost", "project": "ghost"},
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
        mock_store = MagicMock()
        mock_log = MagicMock()

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=mock_pm), \
             patch("backend.management.router.get_store", return_value=mock_store), \
             patch("backend.management.router.get_ingestion_log", return_value=mock_log):
            with pytest.raises(HTTPException) as excinfo:
                await delete_project(
                    "ghost",
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()
        mock_store.assert_not_called()
        mock_log.assert_not_called()

    @pytest.mark.anyio
    async def test_list_papers_rejects_nonexistent_project_for_admin(self, tmp_path):
        reset()
        db = AuthDB(tmp_path / "users.db")
        admin = db.create_user("admin", "secretpw")
        db.seed_admin("admin", "secretpw")
        mock_pm = MagicMock()
        mock_pm.get.return_value = None
        mock_catalog = MagicMock()
        mock_log = MagicMock()

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=mock_pm), \
             patch("backend.management.router.get_catalog", return_value=mock_catalog), \
             patch("backend.management.router.get_ingestion_log", return_value=mock_log):
            with pytest.raises(HTTPException) as excinfo:
                await list_papers(
                    project="ghost",
                    user={"sub": admin["id"], "username": "admin", "is_admin": True},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()
        mock_catalog.assert_not_called()
        mock_log.assert_not_called()

    @pytest.mark.anyio
    async def test_list_papers_rejects_nonexistent_project_before_membership_check(self, tmp_path):
        reset()
        db = AuthDB(tmp_path / "users.db")
        user = db.create_user("member", "secretpw")
        mock_pm = MagicMock()
        mock_pm.get.return_value = None
        mock_catalog = MagicMock()
        mock_log = MagicMock()

        with patch("backend.management.router.get_auth_db", return_value=db), \
             patch("backend.management.router.get_project_manager", return_value=mock_pm), \
             patch("backend.management.router.get_catalog", return_value=mock_catalog), \
             patch("backend.management.router.get_ingestion_log", return_value=mock_log):
            with pytest.raises(HTTPException) as excinfo:
                await list_papers(
                    project="ghost",
                    user={"sub": user["id"], "username": "member", "is_admin": False},
                )

        assert excinfo.value.status_code == 404
        assert "project" in excinfo.value.detail.lower()
        mock_catalog.assert_not_called()
        mock_log.assert_not_called()
