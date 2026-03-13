from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from backend.auth.database import AuthDB
from backend.ingestion.dependencies import reset
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import add_by_doi
from backend.management.router import (
    AddMemberRequest,
    TransferCreatorRequest,
    add_member,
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

        with patch("backend.ingestion.router.get_store", return_value=mock_store), \
             patch("backend.ingestion.router.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.ingestion.router.parse_pdf", return_value=_parsed("10.1234/ghost", "Ghost Paper")), \
             patch(
                 "backend.ingestion.router.resolve_doi",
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
