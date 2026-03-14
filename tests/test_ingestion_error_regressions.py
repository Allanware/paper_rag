from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

import backend.config
from backend.ingestion.ingestion_log import IngestionLog
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import add_by_doi, upload_pdf
from backend.models import IngestionRecord
from backend.management.router import _build_paper_list, delete_paper
from backend.metadata_db import MetadataDB
from backend.paper_service import PaperService


def _parsed(doi: str, title: str) -> ParsedDocument:
    return ParsedDocument(
        title=title,
        sections=[{"text": "Body text", "section_path": "Body", "chunk_type": "text"}],
        metadata={"doi": doi},
    )


class TestIngestionErrorRegressions:
    @pytest.mark.anyio
    async def test_shared_route_failure_does_not_delete_existing_paper_or_success_log(self, tmp_path):
        """Sharing an existing DOI into a project must not hard-delete the original paper on metadata failure."""
        doi = "10.1234/shared-route-fail"
        log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
        log.record(IngestionRecord(
            doi=doi,
            paper_id="existing-paper",
            status="success",
            chunk_count=3,
            title="Existing Paper",
            filename="existing.pdf",
        ))

        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "existing-paper",
            "paper_title": "Existing Paper",
            "paper_authors": "Author A, 2024",
            "paper_year": 2024,
            "paper_doi": doi,
            "paper_journal": "J",
            "projects": ["proj-y"],
            "chunk_count": 3,
        }
        store.add_project_to_paper.return_value = 3

        pm = MagicMock()
        pm.get.return_value = {"name": "proj-x"}
        pm.add_paper.side_effect = RuntimeError("project metadata write failed")

        with patch("backend.ingestion.router.get_ingestion_log", return_value=log), \
             patch("backend.ingestion.router.get_store", return_value=store), \
             patch("backend.ingestion.router.get_project_manager", return_value=pm):
            result = await add_by_doi(
                {"doi": doi, "project": "proj-x"},
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result.get("error"), result
        store.delete_paper.assert_not_called()
        record = log.get_by_doi(doi)
        assert record is not None
        assert record["status"] == "success"
        assert record["paper_id"] == "existing-paper"

    @pytest.mark.anyio
    async def test_add_by_doi_route_failure_rolls_back_new_paper_and_success_log(self, tmp_path):
        """Catalog/project routing failures must not leave a committed successful ingest behind."""
        doi = "10.1234/routefail"
        pdf = tmp_path / "paper.pdf"
        pdf.write_bytes(b"%PDF-fake")

        log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
        store = MagicMock()
        created_ids: list[str] = []

        def add_chunks(_texts, metadatas):
            created_ids.append(metadatas[0].paper_id)
            return [f"{metadatas[0].paper_id}::chunk0"]

        store.find_paper_by_doi.return_value = None
        store.add_chunks.side_effect = add_chunks
        store.delete_paper.return_value = 1

        with patch("backend.ingestion.router.get_ingestion_log", return_value=log), \
             patch("backend.ingestion.router.get_store", return_value=store), \
             patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.paper_service.parse_pdf", return_value=_parsed(doi, "Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": doi,
                     "title": "Paper",
                     "authors": ["Author A"],
                     "year": 2025,
                     "journal": "J",
                 },
             ), \
             patch("backend.ingestion.router.get_catalog") as mock_catalog:
            mock_catalog.return_value.append.side_effect = RuntimeError("catalog write failed")
            result = await add_by_doi(
                {"doi": doi, "core": True},
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert created_ids, "expected add_chunks to create a new paper id"
        assert any("metadata routing failed" in w.lower() for w in result.get("warnings", [])), result
        store.delete_paper.assert_called_once_with(created_ids[0])
        record = log.get_by_doi(doi)
        assert record is None or record["status"] != "success", record

    @pytest.mark.anyio
    async def test_force_route_failure_preserves_old_successful_paper(self, tmp_path):
        """Force replace must not delete the old paper until metadata routing succeeds."""
        doi = "10.1234/force-route-fail"
        pdf = tmp_path / "paper.pdf"
        pdf.write_bytes(b"%PDF-fake")

        log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
        log.record(IngestionRecord(
            doi=doi,
            paper_id="old-paper",
            status="success",
            chunk_count=2,
            title="Old Paper",
            filename="old.pdf",
        ))

        store = MagicMock()
        created_ids: list[str] = []
        deleted_ids: list[str] = []

        def add_chunks(_texts, metadatas):
            created_ids.append(metadatas[0].paper_id)
            return [f"{metadatas[0].paper_id}::chunk0"]

        def delete_paper(paper_id):
            deleted_ids.append(paper_id)
            return 1

        store.find_paper_by_doi.return_value = {
            "paper_id": "old-paper",
            "paper_title": "Old Paper",
            "paper_authors": "Author A, 2024",
            "paper_year": 2024,
            "paper_doi": doi,
            "paper_journal": "J",
            "projects": ["__core__"],
            "chunk_count": 2,
        }
        store.add_chunks.side_effect = add_chunks
        store.delete_paper.side_effect = delete_paper

        catalog = MagicMock()
        catalog.append.side_effect = RuntimeError("catalog write failed")
        pm = MagicMock()

        with patch("backend.ingestion.router.get_ingestion_log", return_value=log), \
             patch("backend.ingestion.router.get_store", return_value=store), \
             patch("backend.ingestion.router.get_catalog", return_value=catalog), \
             patch("backend.ingestion.router.get_project_manager", return_value=pm), \
             patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.paper_service.parse_pdf", return_value=_parsed(doi, "Replacement Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": doi,
                     "title": "Replacement Paper",
                     "authors": ["Author A"],
                     "year": 2025,
                     "journal": "J2",
                 },
             ):
            result = await add_by_doi(
                {"doi": doi, "core": True, "force": True},
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert created_ids, "expected a replacement paper id to be created"
        assert result.get("error"), result
        assert "old-paper" not in deleted_ids
        record = log.get_by_doi(doi)
        assert record is not None
        assert record["status"] == "success"
        assert record["paper_id"] == "old-paper"

    @pytest.mark.anyio
    async def test_move_to_core_route_failure_keeps_paper_visible_in_original_project(self, tmp_path):
        """A move-to-core routing failure should leave the paper visible in its original project."""
        from backend.ingestion.catalog import PaperCatalog
        from backend.management.projects import ProjectManager

        doi = "10.1234/move-route-fail"
        db = MetadataDB(tmp_path / "metadata.db")
        log = IngestionLog(db)
        catalog = PaperCatalog(db)
        pm = ProjectManager(tmp_path / "projects", db)
        pm.create("proj-y", "")
        pm.add_paper("proj-y", {
            "doi": doi,
            "title": "Existing Project Paper",
            "year": 2024,
            "journal": "J",
            "authors": ["Author A"],
            "source": "manual",
        })
        log.record(IngestionRecord(
            doi=doi,
            paper_id="existing-paper",
            status="success",
            chunk_count=4,
            title="Existing Project Paper",
            filename="existing.pdf",
        ))

        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "existing-paper",
            "paper_title": "Existing Project Paper",
            "paper_authors": "Author A, 2024",
            "paper_year": 2024,
            "paper_doi": doi,
            "paper_journal": "J",
            "projects": ["proj-y"],
            "chunk_count": 4,
        }
        store.move_paper_to_core.return_value = 4

        with patch("backend.ingestion.router.get_ingestion_log", return_value=log), \
             patch("backend.ingestion.router.get_store", return_value=store), \
             patch("backend.ingestion.router.get_catalog", return_value=catalog), \
             patch("backend.ingestion.router.get_project_manager", return_value=pm), \
             patch.object(catalog, "append", side_effect=RuntimeError("catalog write failed")):
            result = await add_by_doi(
                {"doi": doi, "core": True},
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert any("metadata routing failed" in w.lower() for w in result.get("warnings", [])), result
        record = log.get_by_doi(doi)
        assert record is not None
        assert record["status"] == "success"
        assert record["paper_id"] == "existing-paper"

        with patch("backend.management.router.get_catalog", return_value=catalog), \
             patch("backend.management.router.get_ingestion_log", return_value=log), \
             patch("backend.management.router.get_project_manager", return_value=pm):
            core_papers = _build_paper_list(scope="core")
            project_papers = _build_paper_list(project="proj-y")

        assert all(p["paper_doi"] != doi for p in core_papers), core_papers
        assert any(p["paper_doi"] == doi for p in project_papers), project_papers

    @pytest.mark.anyio
    async def test_delete_paper_cleanup_failure_does_not_delete_chunks_first(self):
        """Metadata cleanup failures must not leave chunks deleted but metadata stale."""
        store = MagicMock()
        store.list_papers.return_value = [
            {"paper_id": "p1", "paper_doi": "10.1234/deletefail"},
        ]
        store.find_paper_by_doi.return_value = {
            "paper_id": "p1",
            "paper_doi": "10.1234/deletefail",
            "projects": ["proj1"],
            "chunk_count": 1,
        }
        store.delete_paper.return_value = 1

        log = MagicMock()
        log.delete.side_effect = RuntimeError("log delete failed")

        with patch("backend.management.router.get_store", return_value=store), \
             patch("backend.management.router.get_ingestion_log", return_value=log), \
             patch("backend.management.router.get_project_manager", return_value=MagicMock()), \
             patch("backend.management.router.get_catalog", return_value=MagicMock()), \
             patch("backend.management.router.get_auth_db", return_value=MagicMock()):
            result = await delete_paper(
                "p1",
                project=None,
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result.get("warnings"), result
        store.delete_paper.assert_not_called()

    @pytest.mark.anyio
    async def test_add_by_doi_invalid_doi_raises_400(self):
        """Invalid DOI input should be a 400, not a 200 body containing an error dict."""
        with pytest.raises(HTTPException) as excinfo:
            await add_by_doi(
                {"doi": "not a doi", "core": True},
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert excinfo.value.status_code == 400
        assert "doi" in excinfo.value.detail.lower()

    @pytest.mark.anyio
    async def test_upload_route_failure_does_not_leave_doi_pdf_behind(self, tmp_path):
        """A metadata-routing rollback for uploads must clean up the uploaded PDF artifact."""
        from backend.models import IngestionError as IngError

        class TinyUpload:
            def __init__(self):
                self.filename = "paper.pdf"
                self._sent = False

            async def read(self, _size: int = -1) -> bytes:
                if self._sent:
                    return b""
                self._sent = True
                return b"%PDF-fake"

        upload = TinyUpload()
        raw_dir = tmp_path / "raw"
        doi = "10.1234/upload-route-fail"

        store = MagicMock()
        log = MagicMock()
        catalog = MagicMock()
        pm = MagicMock()

        async def fake_ingest_and_route(pdf_path, scope, **kwargs):
            return IngError(
                paper_id=None,
                title="Paper",
                doi=doi,
                error="Metadata routing failed: catalog write failed",
                warnings=["Metadata routing failed, paper rolled back: catalog write failed"],
            )

        with patch.object(backend.config.settings, "data_dir", tmp_path), \
             patch("backend.ingestion.router.get_auth_db", return_value=MagicMock()), \
             patch("backend.ingestion.router.get_store", return_value=store), \
             patch("backend.ingestion.router.get_ingestion_log", return_value=log), \
             patch("backend.ingestion.router.get_catalog", return_value=catalog), \
             patch("backend.ingestion.router.get_project_manager", return_value=pm), \
             patch.object(
                 PaperService, "ingest_and_route",
                 side_effect=fake_ingest_and_route,
             ):
            result = await upload_pdf(
                file=upload,
                project=None,
                core=True,
                force=False,
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result.get("error"), result
        assert not list(raw_dir.glob("*.pdf"))
