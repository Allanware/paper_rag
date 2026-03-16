from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

import backend.config
from backend.ingestion.ingestion_log import IngestionLog
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import DoiRequest, add_by_doi, parse_bib, upload_pdf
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


class _StateStore:
    def __init__(self, papers: list[dict] | None = None):
        self._papers: dict[str, dict] = {
            p["paper_id"]: dict(p) for p in (papers or [])
        }

    def find_paper_by_doi(self, doi: str):
        for paper in self._papers.values():
            if paper.get("paper_doi") == doi:
                return paper
        return None

    def add_chunks(self, _texts, metadatas):
        meta = metadatas[0]
        self._papers[meta.paper_id] = {
            "paper_id": meta.paper_id,
            "paper_title": meta.paper_title,
            "paper_authors": meta.paper_authors,
            "paper_year": meta.paper_year,
            "paper_doi": meta.paper_doi,
            "paper_journal": meta.paper_journal,
            "projects": list(meta.projects),
            "chunk_count": len(metadatas),
        }
        return [f"{m.paper_id}::chunk{m.chunk_index}" for m in metadatas]

    def delete_paper(self, paper_id: str):
        return 1 if self._papers.pop(paper_id, None) else 0

    def add_project_to_paper(self, paper_id: str, project: str):
        paper = self._papers[paper_id]
        if project not in paper["projects"]:
            paper["projects"].append(project)
        return paper["chunk_count"]

    def remove_project_from_paper(self, paper_id: str, project: str):
        paper = self._papers[paper_id]
        paper["projects"] = [p for p in paper["projects"] if p != project]
        return paper["chunk_count"]

    def move_paper_to_core(self, paper_id: str):
        paper = self._papers[paper_id]
        paper["projects"] = ["__core__"]
        return paper["chunk_count"]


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

        service = PaperService(store=store, log=log, catalog=MagicMock(), pm=pm, auth_db=MagicMock())
        with patch("backend.ingestion.router.get_paper_service", return_value=service):
            result = await add_by_doi(
                DoiRequest(doi=doi, project="proj-x"),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result.get("error"), result
        store.delete_paper.assert_not_called()
        # Verify store mutation was rolled back: project tag added then removed
        store.add_project_to_paper.assert_called_once_with("existing-paper", "proj-x")
        store.remove_project_from_paper.assert_called_once_with("existing-paper", "proj-x")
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

        catalog = MagicMock()
        catalog.append.side_effect = RuntimeError("catalog write failed")
        service = PaperService(store=store, log=log, catalog=catalog, pm=MagicMock(), auth_db=MagicMock())
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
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
             ):
            result = await add_by_doi(
                DoiRequest(doi=doi, core=True),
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

        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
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
                DoiRequest(doi=doi, core=True, force=True),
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

        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
             patch.object(catalog, "append", side_effect=RuntimeError("catalog write failed")):
            result = await add_by_doi(
                DoiRequest(doi=doi, core=True),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert any("metadata routing failed" in w.lower() for w in result.get("warnings", [])), result
        record = log.get_by_doi(doi)
        assert record is not None
        assert record["status"] == "success"
        assert record["paper_id"] == "existing-paper"

        # Verify store mutation was rolled back
        store.move_paper_to_core.assert_called_once()
        store.add_project_to_paper.assert_called_once_with("existing-paper", "proj-y")
        store.remove_project_from_paper.assert_called_once_with("existing-paper", "__core__")

        service = PaperService(store=MagicMock(), log=log, catalog=catalog, pm=pm, auth_db=MagicMock())
        with patch("backend.management.router.get_paper_service", return_value=service):
            core_papers = _build_paper_list(scope="core")
            project_papers = _build_paper_list(project="proj-y")

        assert all(p["paper_doi"] != doi for p in core_papers), core_papers
        assert any(p["paper_doi"] == doi for p in project_papers), project_papers

    @pytest.mark.anyio
    async def test_move_to_core_failure_after_catalog_append_does_not_leave_stale_core_listing(self, tmp_path):
        """If project-metadata cleanup fails after catalog append, the core listing should be rolled back too."""
        from backend.ingestion.catalog import PaperCatalog
        from backend.management.projects import ProjectManager
        from backend.models import CoreScope, IngestionError

        doi = "10.1234/move-core-stale"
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

        store = _StateStore([
            {
                "paper_id": "existing-paper",
                "paper_title": "Existing Project Paper",
                "paper_authors": "Author A, 2024",
                "paper_year": 2024,
                "paper_doi": doi,
                "paper_journal": "J",
                "projects": ["proj-y"],
                "chunk_count": 4,
            }
        ])
        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())

        with patch.object(pm, "remove_paper_from_all", side_effect=RuntimeError("pm cleanup failed")):
            result = await service.ingest_and_route(None, CoreScope(), doi=doi)

        assert isinstance(result, IngestionError)

        service = PaperService(store=MagicMock(), log=log, catalog=catalog, pm=pm, auth_db=MagicMock())
        with patch("backend.management.router.get_paper_service", return_value=service):
            core_papers = _build_paper_list(scope="core")
            project_papers = _build_paper_list(project="proj-y")

        assert all(p["paper_doi"] != doi for p in core_papers), core_papers
        assert any(p["paper_doi"] == doi for p in project_papers), project_papers

    @pytest.mark.anyio
    async def test_force_reingest_to_project_keeps_new_project_metadata(self, tmp_path):
        """Force replace into a project should not delete the newly routed project metadata."""
        from backend.ingestion.catalog import PaperCatalog
        from backend.management.projects import ProjectManager
        from backend.models import ProjectScope, IngestResult

        doi = "10.1234/force-project-visible"
        pdf = tmp_path / "paper.pdf"
        pdf.write_bytes(b"%PDF-fake")

        db = MetadataDB(tmp_path / "metadata.db")
        log = IngestionLog(db)
        catalog = PaperCatalog(db)
        pm = ProjectManager(tmp_path / "projects", db)
        pm.create("force-proj", "")
        catalog.append({
            "doi": doi,
            "title": "Old Core Paper",
            "year": 2024,
            "journal": "J",
            "authors": ["Old Author"],
            "source": "manual",
        })
        log.record(IngestionRecord(
            doi=doi,
            paper_id="old-paper",
            status="success",
            chunk_count=1,
            title="Old Core Paper",
            filename="old.pdf",
        ))

        store = _StateStore([
            {
                "paper_id": "old-paper",
                "paper_title": "Old Core Paper",
                "paper_authors": "Old Author, 2024",
                "paper_year": 2024,
                "paper_doi": doi,
                "paper_journal": "J",
                "projects": ["__core__"],
                "chunk_count": 1,
            }
        ])
        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())

        with patch("backend.paper_service.parse_pdf", return_value=_parsed(doi, "Replacement Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": doi,
                     "title": "Replacement Paper",
                     "authors": ["New Author"],
                     "year": 2025,
                     "journal": "J2",
                 },
             ):
            result = await service.ingest_and_route(pdf, ProjectScope("force-proj"), doi=doi, force=True)

        assert isinstance(result, IngestResult)

        assert all(p["doi"] != doi for p in catalog.list_all()), catalog.list_all()
        assert any(p["doi"] == doi for p in pm.get_papers("force-proj")), pm.get_papers("force-proj")

    @pytest.mark.anyio
    async def test_force_reingest_into_project_does_not_remove_new_project_metadata(self, tmp_path):
        """Force cleanup must not delete the replacement project's metadata by DOI."""
        from backend.ingestion.catalog import PaperCatalog
        from backend.management.projects import ProjectManager
        from backend.models import ProjectScope, IngestResult

        doi = "10.1234/force-project-cleanup"
        pdf = tmp_path / "paper.pdf"
        pdf.write_bytes(b"%PDF-fake")

        db = MetadataDB(tmp_path / "metadata.db")
        log = IngestionLog(db)
        catalog = PaperCatalog(db)
        pm = ProjectManager(tmp_path / "projects", db)
        pm.create("proj-x", "")
        catalog.append({
            "doi": doi,
            "title": "Old Core Paper",
            "year": 2024,
            "journal": "J",
            "authors": ["Old Author"],
            "source": "manual",
        })
        log.record(IngestionRecord(
            doi=doi,
            paper_id="old-paper",
            status="success",
            chunk_count=1,
            title="Old Core Paper",
            filename="old.pdf",
        ))

        store = _StateStore([
            {
                "paper_id": "old-paper",
                "paper_title": "Old Core Paper",
                "paper_authors": "Old Author, 2024",
                "paper_year": 2024,
                "paper_doi": doi,
                "paper_journal": "J",
                "projects": ["__core__"],
                "chunk_count": 1,
            }
        ])
        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())

        with patch("backend.paper_service.parse_pdf", return_value=_parsed(doi, "Replacement Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": doi,
                     "title": "Replacement Paper",
                     "authors": ["New Author"],
                     "year": 2025,
                     "journal": "J2",
                 },
             ):
            result = await service.ingest_and_route(pdf, ProjectScope("proj-x"), doi=doi, force=True)

        assert isinstance(result, IngestResult)
        assert all(p["doi"] != doi for p in catalog.list_all()), catalog.list_all()
        assert any(p["doi"] == doi for p in pm.get_papers("proj-x")), pm.get_papers("proj-x")

    @pytest.mark.anyio
    async def test_move_to_core_failure_after_catalog_append_removes_stale_core_entry(self, tmp_path):
        """Rollback for move-to-core must remove a core catalog row appended before failure."""
        from backend.ingestion.catalog import PaperCatalog
        from backend.management.projects import ProjectManager
        from backend.models import CoreScope, IngestionError

        doi = "10.1234/move-core-rollback"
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

        store = _StateStore([
            {
                "paper_id": "existing-paper",
                "paper_title": "Existing Project Paper",
                "paper_authors": "Author A, 2024",
                "paper_year": 2024,
                "paper_doi": doi,
                "paper_journal": "J",
                "projects": ["proj-y"],
                "chunk_count": 4,
            }
        ])
        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())

        with patch.object(pm, "remove_paper_from_all", side_effect=RuntimeError("pm cleanup failed")):
            result = await service.ingest_and_route(None, CoreScope(), doi=doi)

        assert isinstance(result, IngestionError)
        assert all(p["doi"] != doi for p in catalog.list_all()), catalog.list_all()
        assert any(p["doi"] == doi for p in pm.get_papers("proj-y")), pm.get_papers("proj-y")

    @pytest.mark.anyio
    async def test_delete_paper_metadata_failure_still_deletes_chunks_and_reports_warning(self):
        """Chunks are deleted first; metadata cleanup failure is reported as a warning."""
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

        service = PaperService(store=store, log=log, catalog=MagicMock(), pm=MagicMock(), auth_db=MagicMock())
        with patch("backend.management.router.get_paper_service", return_value=service):
            result = await delete_paper(
                "p1",
                project=None,
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        # Chunks are deleted first (irreversible)
        store.delete_paper.assert_called_once_with("p1")
        assert result["deleted_chunks"] == 1
        # Metadata failure reported as warning
        assert result.get("warnings"), result

    def test_delete_paper_store_failure_does_not_remove_metadata_first(self):
        """If chunk deletion fails, metadata should not already be gone."""
        store = MagicMock()
        store.list_papers.return_value = [
            {"paper_id": "p1", "paper_doi": "10.1234/delete-store-fail"},
        ]
        store.find_paper_by_doi.return_value = {
            "paper_id": "p1",
            "paper_doi": "10.1234/delete-store-fail",
            "projects": ["proj1"],
            "chunk_count": 1,
        }
        store.delete_paper.side_effect = RuntimeError("chroma delete failed")

        log = MagicMock()
        catalog = MagicMock()
        pm = MagicMock()
        auth_db = MagicMock()
        auth_db.is_project_member.return_value = True

        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=auth_db)

        with pytest.raises(RuntimeError):
            service.delete_paper(
                "p1",
                project=None,
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        log.delete.assert_not_called()
        catalog.remove.assert_not_called()
        pm.remove_paper_from_all.assert_not_called()

    def test_shared_scoped_delete_rolls_back_store_mutation_when_project_metadata_delete_fails(self):
        """Scoped delete for shared papers must not drop store access before metadata removal succeeds."""
        store = _StateStore([
            {
                "paper_id": "p1",
                "paper_title": "Shared Paper",
                "paper_authors": "Author A, 2024",
                "paper_year": 2024,
                "paper_doi": "10.1234/shared-delete-fail",
                "paper_journal": "J",
                "projects": ["proj1", "proj2"],
                "chunk_count": 1,
            }
        ])
        store.list_papers = lambda: [  # type: ignore[method-assign]
            {"paper_id": "p1", "paper_doi": "10.1234/shared-delete-fail"},
        ]

        pm = MagicMock()
        pm.remove_paper.side_effect = RuntimeError("project metadata delete failed")
        auth_db = MagicMock()
        auth_db.is_project_member.return_value = True

        service = PaperService(store=store, log=MagicMock(), catalog=MagicMock(), pm=pm, auth_db=auth_db)

        with pytest.raises(RuntimeError):
            service.delete_paper(
                "p1",
                project="proj1",
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert "proj1" in store._papers["p1"]["projects"]

    def test_shared_scoped_delete_store_failure_does_not_remove_project_metadata_first(self, tmp_path):
        """If scoped store cleanup fails, the project's metadata row should not already be gone."""
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        db = MetadataDB(tmp_path / "metadata.db")
        pm = ProjectManager(tmp_path / "projects", db)
        pm.create("proj1", "")
        pm.add_paper("proj1", {
            "doi": "10.1234/shared-store-fail",
            "title": "Shared Paper",
            "year": 2024,
            "journal": "J",
            "authors": ["Author A"],
            "source": "manual",
        })

        store = MagicMock()
        store.list_papers.return_value = [
            {"paper_id": "p1", "paper_doi": "10.1234/shared-store-fail"},
        ]
        store.find_paper_by_doi.return_value = {
            "paper_id": "p1",
            "paper_doi": "10.1234/shared-store-fail",
            "projects": ["proj1", "proj2"],
            "chunk_count": 1,
        }
        store.remove_project_from_paper.side_effect = RuntimeError("store project-tag removal failed")

        auth_db = MagicMock()
        auth_db.is_project_member.return_value = True

        service = PaperService(store=store, log=MagicMock(), catalog=MagicMock(), pm=pm, auth_db=auth_db)

        with pytest.raises(RuntimeError):
            service.delete_paper(
                "p1",
                project="proj1",
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert any(p["doi"] == "10.1234/shared-store-fail" for p in pm.get_papers("proj1"))

    def test_cleanup_project_papers_metadata_failure_still_deletes_chunks(self):
        """Chunks are deleted first; metadata cleanup failure does not prevent chunk deletion."""
        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "p1",
            "paper_doi": "10.1234/project-cleanup-partial",
            "projects": ["proj1"],
            "chunk_count": 1,
        }
        store.delete_paper.return_value = 1

        pm = MagicMock()
        pm.get_paper_dois.return_value = ["10.1234/project-cleanup-partial"]

        log = MagicMock()
        log.delete.side_effect = RuntimeError("log cleanup failed")

        service = PaperService(store=store, log=log, catalog=MagicMock(), pm=pm, auth_db=MagicMock())

        with pytest.raises(RuntimeError):
            service.cleanup_project_papers("proj1")

        # Chunks are deleted first (irreversible), metadata failure propagates after
        store.delete_paper.assert_called_once_with("p1")

    def test_cleanup_project_papers_store_failure_does_not_remove_metadata_first(self):
        """If project cleanup cannot delete chunks, log/PDF cleanup should not already be committed."""
        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "p1",
            "paper_doi": "10.1234/project-store-fail",
            "projects": ["proj1"],
            "chunk_count": 1,
        }
        store.delete_paper.side_effect = RuntimeError("chroma delete failed")

        pm = MagicMock()
        pm.get_paper_dois.return_value = ["10.1234/project-store-fail"]

        log = MagicMock()
        service = PaperService(store=store, log=log, catalog=MagicMock(), pm=pm, auth_db=MagicMock())

        with patch("backend.paper_service._unlink_pdf") as unlink_pdf:
            with pytest.raises(RuntimeError):
                service.cleanup_project_papers("proj1")

        log.delete.assert_not_called()
        unlink_pdf.assert_not_called()

    def test_cleanup_project_papers_zero_deleted_chunks_does_not_remove_metadata(self):
        """A zero-row exclusive delete must not strip metadata as if chunks were deleted."""
        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "p1",
            "paper_doi": "10.1234/project-zero-delete",
            "projects": ["proj1"],
            "chunk_count": 1,
        }
        store.delete_paper.return_value = 0

        pm = MagicMock()
        pm.get_paper_dois.return_value = ["10.1234/project-zero-delete"]

        log = MagicMock()
        service = PaperService(store=store, log=log, catalog=MagicMock(), pm=pm, auth_db=MagicMock())

        with patch("backend.paper_service._unlink_pdf") as unlink_pdf:
            with pytest.raises(RuntimeError):
                service.cleanup_project_papers("proj1")

        log.delete.assert_not_called()
        unlink_pdf.assert_not_called()

    def test_cleanup_project_papers_shared_zero_detach_does_not_report_success(self):
        """A shared-paper detach that touches zero chunks must fail instead of silently succeeding."""
        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "p1",
            "paper_doi": "10.1234/project-zero-detach",
            "projects": ["proj1", "proj2"],
            "chunk_count": 1,
        }
        store.remove_project_from_paper.return_value = 0

        pm = MagicMock()
        pm.get_paper_dois.return_value = ["10.1234/project-zero-detach"]

        service = PaperService(store=store, log=MagicMock(), catalog=MagicMock(), pm=pm, auth_db=MagicMock())

        with pytest.raises(RuntimeError):
            service.cleanup_project_papers("proj1")

    def test_force_cleanup_old_delete_failure_does_not_strip_old_metadata_first(self):
        """Force cleanup should not remove old catalog/project metadata before old chunks are deleted."""
        from backend.models import IngestResult, ProjectScope
        from backend.paper_service import _ForceContext

        store = MagicMock()
        store.delete_paper.side_effect = RuntimeError("delete old failed")
        catalog = MagicMock()
        pm = MagicMock()
        service = PaperService(store=store, log=MagicMock(), catalog=catalog, pm=pm, auth_db=MagicMock())

        result = IngestResult(
            paper_id="new-paper",
            title="New Paper",
            authors=["Author A"],
            year=2025,
            doi="10.1234/force-cleanup-old",
            journal="J",
            chunks=1,
        )
        ctx = _ForceContext(
            old_paper_id="old-paper",
            old_log_entry={
                "paper_id": "old-paper",
                "status": "success",
                "chunk_count": 1,
                "title": "Old Paper",
                "filename": "old.pdf",
            },
            old_projects=["__core__"],
        )

        service.cleanup_force_old_paper(result, ctx, ProjectScope("proj1"))

        store.delete_paper.assert_called_once_with("old-paper")
        catalog.remove.assert_not_called()
        assert result.warnings

    def test_force_cleanup_zero_deleted_chunks_does_not_strip_old_metadata(self):
        """A zero-row old-paper delete should be treated as cleanup failure, not success."""
        from backend.models import IngestResult, ProjectScope
        from backend.paper_service import _ForceContext

        store = MagicMock()
        store.delete_paper.return_value = 0
        catalog = MagicMock()
        pm = MagicMock()
        service = PaperService(store=store, log=MagicMock(), catalog=catalog, pm=pm, auth_db=MagicMock())

        result = IngestResult(
            paper_id="new-paper",
            title="New Paper",
            authors=["Author A"],
            year=2025,
            doi="10.1234/force-zero-delete",
            journal="J",
            chunks=1,
        )
        ctx = _ForceContext(
            old_paper_id="old-paper",
            old_log_entry=None,
            old_projects=["__core__", "proj1"],
        )

        service.cleanup_force_old_paper(result, ctx, ProjectScope("proj2"))

        store.delete_paper.assert_called_once_with("old-paper")
        catalog.remove.assert_not_called()
        pm.remove_paper.assert_not_called()
        assert result.warnings

    @pytest.mark.anyio
    async def test_success_log_write_failure_allows_clean_reingest(self, tmp_path):
        """If the final success-log write fails and chunks are rolled back,
        the DOI should be cleanly re-ingestable."""
        from backend.models import CoreScope, IngestResult

        class _Store:
            def __init__(self):
                self._papers: dict[str, dict] = {}
                self.add_calls = 0

            def find_paper_by_doi(self, doi):
                for paper in self._papers.values():
                    if paper["paper_doi"] == doi:
                        return paper
                return None

            def add_chunks(self, _texts, metadatas):
                self.add_calls += 1
                meta = metadatas[0]
                self._papers[meta.paper_id] = {
                    "paper_id": meta.paper_id,
                    "paper_title": meta.paper_title,
                    "paper_authors": meta.paper_authors,
                    "paper_year": meta.paper_year,
                    "paper_doi": meta.paper_doi,
                    "paper_journal": meta.paper_journal,
                    "projects": list(meta.projects),
                    "chunk_count": len(metadatas),
                }
                return [f"{meta.paper_id}::chunk{i}" for i, _ in enumerate(metadatas)]

            def delete_paper(self, paper_id):
                return 1 if self._papers.pop(paper_id, None) else 0

        fail_count = 0

        class _Log:
            def get_by_doi(self, doi):
                return None

            def try_claim(self, doi):
                return True

            def force_claim(self, doi):
                return True

            def force_release(self, doi):
                return None

            def record(self, entry):
                nonlocal fail_count
                if entry.status == "success" and fail_count == 0:
                    fail_count += 1
                    raise RuntimeError("log write failed")

            def delete(self, doi):
                return True

        pdf = tmp_path / "log-fail.pdf"
        pdf.write_bytes(b"%PDF-fake")

        store = _Store()
        service = PaperService(
            store=store,
            log=_Log(),
            catalog=MagicMock(),
            pm=MagicMock(),
            auth_db=MagicMock(),
        )

        with patch("backend.paper_service.parse_pdf", return_value=_parsed("10.1234/log-fail", "Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": "10.1234/log-fail",
                     "title": "Paper",
                     "authors": ["Author A"],
                     "year": 2025,
                     "journal": "J",
                 },
             ):
            with pytest.raises(RuntimeError):
                await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/log-fail")

            # After rollback, chunks are gone — reingest succeeds cleanly
            second = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/log-fail")
            assert isinstance(second, IngestResult)

        assert store.add_calls == 2

    @pytest.mark.anyio
    async def test_success_log_write_failure_rolls_back_stored_chunks(self, tmp_path):
        """A final success-log write failure should not leave hidden stored chunks behind."""
        from backend.models import CoreScope

        class _Store:
            def __init__(self):
                self._papers: dict[str, dict] = {}

            def find_paper_by_doi(self, doi):
                for paper in self._papers.values():
                    if paper["paper_doi"] == doi:
                        return paper
                return None

            def add_chunks(self, _texts, metadatas):
                meta = metadatas[0]
                self._papers[meta.paper_id] = {
                    "paper_id": meta.paper_id,
                    "paper_title": meta.paper_title,
                    "paper_authors": meta.paper_authors,
                    "paper_year": meta.paper_year,
                    "paper_doi": meta.paper_doi,
                    "paper_journal": meta.paper_journal,
                    "projects": list(meta.projects),
                    "chunk_count": len(metadatas),
                }
                return [f"{meta.paper_id}::chunk0"]

            def delete_paper(self, paper_id):
                return 1 if self._papers.pop(paper_id, None) else 0

        class _Log:
            def get_by_doi(self, doi):
                return None

            def try_claim(self, doi):
                return True

            def force_claim(self, doi):
                return True

            def force_release(self, doi):
                return None

            def record(self, entry):
                if entry.status == "success":
                    raise RuntimeError("log write failed")

            def delete(self, doi):
                return True

        pdf = tmp_path / "log-fail-rollback.pdf"
        pdf.write_bytes(b"%PDF-fake")

        store = _Store()
        service = PaperService(
            store=store,
            log=_Log(),
            catalog=MagicMock(),
            pm=MagicMock(),
            auth_db=MagicMock(),
        )

        with patch("backend.paper_service.parse_pdf", return_value=_parsed("10.1234/log-fail-rollback", "Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": "10.1234/log-fail-rollback",
                     "title": "Paper",
                     "authors": ["Author A"],
                     "year": 2025,
                     "journal": "J",
                 },
             ):
            with pytest.raises(RuntimeError):
                await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/log-fail-rollback")

        assert store.find_paper_by_doi("10.1234/log-fail-rollback") is None

    def test_shared_route_does_not_publish_project_metadata_when_store_update_touches_zero_chunks(self):
        """Sharing should fail if no chunk metadata was actually updated."""
        from backend.models import ProjectScope, SharedResult

        store = MagicMock()
        store.add_project_to_paper.return_value = 0
        pm = MagicMock()
        service = PaperService(store=store, log=MagicMock(), catalog=MagicMock(), pm=pm, auth_db=MagicMock())
        outcome = SharedResult(
            paper_id="paper-1",
            title="Paper",
            chunks=3,
            doi="10.1234/shared-zero",
            authors="Author A, 2025",
            year=2025,
            journal="J",
            message="shared",
        )

        with pytest.raises(RuntimeError):
            service.route_paper(outcome, scope=ProjectScope("proj-x"))

        pm.add_paper.assert_not_called()

    def test_move_to_core_does_not_publish_catalog_metadata_when_store_update_touches_zero_chunks(self):
        """Move-to-core should fail if no chunk metadata was actually updated."""
        from backend.models import MovedToCoreResult, CoreScope

        store = MagicMock()
        store.move_paper_to_core.return_value = 0
        catalog = MagicMock()
        pm = MagicMock()
        service = PaperService(store=store, log=MagicMock(), catalog=catalog, pm=pm, auth_db=MagicMock())
        outcome = MovedToCoreResult(
            paper_id="paper-1",
            title="Paper",
            chunks=3,
            doi="10.1234/move-zero",
            authors="Author A, 2025",
            year=2025,
            journal="J",
            previous_projects=["proj-x"],
            message="moved",
        )

        with pytest.raises(RuntimeError):
            service.route_paper(outcome, scope=CoreScope())

        catalog.append.assert_not_called()
        pm.remove_paper_from_all.assert_not_called()

    def test_shared_scoped_delete_does_not_report_success_when_store_update_touches_zero_chunks(self):
        """Scoped delete should fail and preserve metadata if no chunk metadata was updated."""
        class _Store:
            def list_papers(self):
                return [{"paper_id": "paper-1", "paper_doi": "10.1234/delete-zero"}]

            def find_paper_by_doi(self, doi):
                return {"projects": ["proj-x", "proj-y"]}

            def remove_project_from_paper(self, paper_id, project):
                return 0

        class _PM:
            def __init__(self):
                self.entries = {"proj-x": [{"doi": "10.1234/delete-zero", "title": "Paper"}]}

            def get_papers(self, project):
                return list(self.entries.get(project, []))

            def remove_paper(self, project, doi):
                self.entries[project] = [p for p in self.entries.get(project, []) if p["doi"] != doi]

            def add_paper(self, project, entry):
                self.entries.setdefault(project, []).append(entry)

        class _AuthDB:
            def is_project_member(self, project, user_id):
                return True

        pm = _PM()
        service = PaperService(
            store=_Store(),
            log=MagicMock(),
            catalog=MagicMock(),
            pm=pm,
            auth_db=_AuthDB(),
        )

        with pytest.raises(RuntimeError):
            service.delete_paper("paper-1", project="proj-x", user={"sub": 1, "is_admin": False})

        assert pm.entries["proj-x"] == [{"doi": "10.1234/delete-zero", "title": "Paper"}]

    def test_full_delete_does_not_strip_metadata_when_store_deletes_zero_chunks(self):
        """Full delete should fail before metadata cleanup if no chunks were actually removed."""
        class _Store:
            def list_papers(self):
                return [{"paper_id": "paper-1", "paper_doi": "10.1234/full-delete-zero"}]

            def find_paper_by_doi(self, doi):
                return {"projects": ["proj-x"]}

            def delete_paper(self, paper_id):
                return 0

        log = MagicMock()
        catalog = MagicMock()
        pm = MagicMock()

        class _AuthDB:
            def is_project_member(self, project, user_id):
                return True

        service = PaperService(
            store=_Store(),
            log=log,
            catalog=catalog,
            pm=pm,
            auth_db=_AuthDB(),
        )

        with pytest.raises(RuntimeError):
            service.delete_paper("paper-1", user={"sub": 1, "is_admin": False})

        log.delete.assert_not_called()
        catalog.remove.assert_not_called()
        pm.remove_paper_from_all.assert_not_called()

    @pytest.mark.anyio
    async def test_add_by_doi_invalid_doi_raises_400(self):
        """Invalid DOI input should be a 400, not a 200 body containing an error dict."""
        with pytest.raises(HTTPException) as excinfo:
            await add_by_doi(
                DoiRequest(doi="not a doi", core=True),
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

        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())
        with patch.object(backend.config.settings, "data_dir", tmp_path), \
             patch("backend.ingestion.router.get_paper_service", return_value=service), \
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

    @pytest.mark.anyio
    async def test_upload_rename_failure_does_not_delete_existing_cached_pdf(self, tmp_path):
        """A final rename failure must not destroy the previous cached DOI PDF."""
        from backend.models import IngestResult as IngResult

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
        raw_dir.mkdir(parents=True, exist_ok=True)
        doi = "10.1234/rename-fail"
        cached = raw_dir / "10.1234_rename-fail.pdf"
        cached.write_bytes(b"old-pdf")

        service = MagicMock()
        service.resolve_and_authorize.return_value = MagicMock()
        service.ingest_and_route = AsyncMock(return_value=IngResult(
            paper_id="p1",
            title="Paper",
            authors=[],
            year=2024,
            doi=doi,
            journal="",
            chunks=1,
        ))

        with patch.object(backend.config.settings, "data_dir", tmp_path), \
             patch("backend.ingestion.router.get_paper_service", return_value=service), \
             patch("pathlib.Path.rename", side_effect=OSError("rename boom")):
            result = await upload_pdf(
                file=upload,
                project="proj",
                core=False,
                force=False,
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result["paper_id"] == "p1"
        assert cached.exists()

    @pytest.mark.anyio
    async def test_parse_bib_parser_failure_returns_400(self):
        """Malformed or unsupported BibTeX should return 400 instead of bubbling a parser exception."""
        class TinyBibUpload:
            def __init__(self):
                self.filename = "refs.bib"
                self._sent = False

            async def read(self, _size: int = -1) -> bytes:
                if self._sent:
                    return b""
                self._sent = True
                return b"@article{broken"

        file = TinyBibUpload()

        with patch("backend.ingestion.router.bibtexparser.loads", side_effect=ValueError("bad bib")):
            with pytest.raises(HTTPException) as excinfo:
                await parse_bib(file=file, user={"sub": 1, "username": "admin", "is_admin": True})

        assert excinfo.value.status_code == 400
        assert "bib" in excinfo.value.detail.lower()
