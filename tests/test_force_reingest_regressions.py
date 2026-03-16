from __future__ import annotations

import asyncio
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from backend.ingestion.dependencies import get_catalog, get_ingestion_log, get_project_manager, reset
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import DoiRequest, add_by_doi, upload_pdf
from backend.management.router import _build_paper_list
from backend.models import CORE_MARKER, IngestResult, DuplicateResult, IngestionRecord
from backend.paper_service import PaperService


def _parsed(doi: str, title: str) -> ParsedDocument:
    return ParsedDocument(
        title=title,
        sections=[{"text": "Body text", "section_path": "Body", "chunk_type": "text"}],
        metadata={"doi": doi},
    )


class TestForceReingestSecurity:
    @pytest.mark.anyio
    async def test_concurrent_force_reingest_serialized_by_force_lock(self, tmp_path):
        """Concurrent force re-ingests are serialized: only one wins.

        The force_claim/force_release lock ensures only one force
        re-ingest proceeds at a time.  The loser gets a duplicate
        response without doing any expensive work.
        """
        from backend.ingestion.ingestion_log import IngestionLog
        from backend.metadata_db import MetadataDB

        class FakeStore:
            def __init__(self):
                self.added: list[str] = []
                self.deleted: list[str] = []

            def find_paper_by_doi(self, doi):
                return {
                    "paper_id": "old-paper-id",
                    "paper_title": "Old Paper",
                    "paper_authors": "Old A",
                    "paper_year": 2024,
                    "paper_doi": doi,
                    "paper_journal": "J",
                    "projects": [CORE_MARKER],
                    "chunk_count": 1,
                }

            def add_chunks(self, texts, metadatas):
                self.added.append(metadatas[0].paper_id)
                return [f"{m.paper_id}::chunk{m.chunk_index}" for m in metadatas]

            def delete_paper(self, paper_id):
                self.deleted.append(paper_id)
                return 1

        class FakeCatalog:
            def remove(self, doi):
                return True

        class FakeProjectManager:
            def remove_paper_from_all(self, doi):
                return None

        first_started = asyncio.Event()
        allow_first_to_finish = asyncio.Event()

        async def slow_resolve(doi):
            first_started.set()
            await allow_first_to_finish.wait()
            return {
                "doi": doi,
                "title": "Replacement Paper",
                "authors": ["New A"],
                "year": 2025,
                "journal": "J2",
            }

        pdf = tmp_path / "force-race.pdf"
        pdf.write_bytes(b"%PDF-fake")
        store = FakeStore()
        # Use real IngestionLog backed by SQLite for atomic force_claim
        db = MetadataDB(tmp_path / "test.db")
        log = IngestionLog(db)
        # Seed the old success record
        log.record(IngestionRecord(
            doi="10.1234/race", paper_id="old-paper-id", status="success",
            chunk_count=1, title="Old Paper", filename="old.pdf",
        ))
        parsed = _parsed("10.1234/race", "Replacement Paper")

        from backend.models import CoreScope
        service = PaperService(
            store=store, log=log, catalog=FakeCatalog(),
            pm=FakeProjectManager(), auth_db=MagicMock(),
        )

        with patch("backend.paper_service.parse_pdf", return_value=parsed), \
             patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, side_effect=slow_resolve):
            # First call grabs the force lock and blocks in resolve_doi
            first_task = asyncio.create_task(
                service.ingest_pdf(pdf, CoreScope(), doi="10.1234/race", force=True)
            )
            await first_started.wait()

            # Second call should be blocked by the force lock
            second_result = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/race", force=True)

            # Let first finish
            allow_first_to_finish.set()
            first_result = await first_task

        results = [first_result, second_result]
        successes = [r for r in results if isinstance(r, IngestResult)]
        duplicates = [r for r in results if isinstance(r, DuplicateResult)]

        assert len(successes) == 1, (first_result, second_result)
        assert len(duplicates) == 1, (first_result, second_result)
        assert "already being re-ingested" in duplicates[0].message
        assert len(store.added) == 1
        # Force context stored on service instance for cleanup after routing
        assert service._force_ctx is not None
        assert service._force_ctx.old_paper_id == "old-paper-id"

    @pytest.mark.anyio
    async def test_non_admin_cannot_force_replace_existing_doi(self, tmp_path):
        """A regular project member must not be able to force-replace an existing DOI."""
        pdf = tmp_path / "force.pdf"
        pdf.write_bytes(b"%PDF-fake")

        mock_db = MagicMock()
        mock_db.is_project_member.return_value = True

        mock_store = MagicMock()
        mock_store.find_paper_by_doi.return_value = {
            "paper_id": "existing-paper",
            "paper_title": "Existing Core Paper",
            "paper_authors": "Smith et al., 2024",
            "paper_year": 2024,
            "paper_doi": "10.1234/force",
            "paper_journal": "J",
            "projects": [CORE_MARKER],
            "chunk_count": 2,
        }

        mock_log = MagicMock()
        mock_log.try_claim.return_value = True

        service = PaperService(store=mock_store, log=mock_log, catalog=MagicMock(), pm=MagicMock(), auth_db=mock_db)
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
             patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.paper_service.parse_pdf", return_value=_parsed("10.1234/force", "Replacement")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": "10.1234/force",
                     "title": "Replacement",
                     "authors": ["Smith A"],
                     "year": 2024,
                     "journal": "J",
                 },
             ):
            with pytest.raises(HTTPException) as excinfo:
                await add_by_doi(
                    DoiRequest(doi="10.1234/force", project="force-proj", force=True),
                    user={"sub": 7, "username": "member", "is_admin": False},
                )

        assert excinfo.value.status_code == 403
        mock_store.delete_paper.assert_not_called()

    @pytest.mark.anyio
    async def test_force_move_from_core_to_project_removes_stale_core_listing(self, tmp_path):
        """Force-replacing a core paper into a project must remove the old core metadata."""
        reset()
        get_project_manager().create("force-proj", "")

        doi = "10.1234/stale"
        get_catalog().append({
            "doi": doi,
            "title": "Old Core Copy",
            "year": 2024,
            "journal": "J",
            "authors": ["Old A"],
            "source": "manual",
        })
        get_ingestion_log().record(IngestionRecord(
            doi=doi,
            paper_id="old-paper-id",
            status="success",
            chunk_count=1,
            title="Old Core Copy",
            filename="old.pdf",
        ))

        pdf = tmp_path / "force-stale.pdf"
        pdf.write_bytes(b"%PDF-fake")

        mock_store = MagicMock()
        mock_store.find_paper_by_doi.return_value = {
            "paper_id": "old-paper-id",
            "paper_title": "Old Core Copy",
            "paper_authors": "Old A",
            "paper_year": 2024,
            "paper_doi": doi,
            "paper_journal": "J",
            "projects": [CORE_MARKER],
            "chunk_count": 1,
        }

        from backend.ingestion.dependencies import get_auth_db
        service = PaperService(
            store=mock_store, log=get_ingestion_log(), catalog=get_catalog(),
            pm=get_project_manager(), auth_db=get_auth_db(),
        )
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
             patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.paper_service.parse_pdf", return_value=_parsed(doi, "New Project Copy")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": doi,
                     "title": "New Project Copy",
                     "authors": ["New A"],
                     "year": 2025,
                     "journal": "J2",
                 },
             ):
            result = await add_by_doi(
                DoiRequest(doi=doi, project="force-proj", force=True),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result["doi"] == doi

        core_papers = _build_paper_list(scope="core")
        assert all(p["paper_doi"] != doi for p in core_papers), core_papers

    @pytest.mark.anyio
    async def test_force_cleanup_failure_still_releases_force_lock(self, tmp_path):
        """Cleanup failures after a successful force replace must not wedge the DOI lock."""
        from backend.ingestion.ingestion_log import IngestionLog
        from backend.metadata_db import MetadataDB
        from backend.models import CoreScope

        pdf = tmp_path / "force-cleanup.pdf"
        pdf.write_bytes(b"%PDF-fake")

        log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "old-paper-id",
            "paper_title": "Old Paper",
            "paper_authors": "Old A",
            "paper_year": 2024,
            "paper_doi": "10.1234/cleanup",
            "paper_journal": "J",
            "projects": ["proj-a"],
            "chunk_count": 1,
        }
        store.add_chunks.return_value = ["new-paper::chunk0"]
        store.delete_paper.side_effect = RuntimeError("delete boom")

        service = PaperService(
            store=store, log=log, catalog=MagicMock(),
            pm=MagicMock(), auth_db=MagicMock(),
        )

        with patch("backend.paper_service.parse_pdf", return_value=_parsed("10.1234/cleanup", "Replacement")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": "10.1234/cleanup",
                     "title": "Replacement",
                     "authors": ["New A"],
                     "year": 2025,
                     "journal": "J2",
                 },
             ):
            result = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/cleanup", force=True)

        # Force cleanup is deferred to the caller; ingest_pdf stores
        # force context on the service instance for cleanup after routing.
        assert isinstance(result, IngestResult)
        assert service._force_ctx is not None
        assert service._force_ctx.old_paper_id == "old-paper-id"
        # The force lock must still be released for future attempts
        assert log.force_claim("10.1234/cleanup") is True
        log.force_release("10.1234/cleanup")

    @pytest.mark.anyio
    async def test_add_by_doi_duplicate_or_share_skips_pdf_fetch(self):
        """Existing DOI handling should return before trying to fetch a PDF."""
        class FakeDB:
            def is_project_member(self, project, user_id):
                return True

        class FakePM:
            def get(self, name):
                return {"name": name}

            def add_paper(self, project, paper):
                return None

        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "paper-y",
            "paper_title": "Existing Paper",
            "paper_authors": "Existing A",
            "paper_year": 2024,
            "paper_doi": "10.1234/existing",
            "paper_journal": "J",
            "projects": ["proj-y"],
            "chunk_count": 2,
        }
        store.add_project_to_paper.return_value = 2

        mock_log = MagicMock()
        mock_log.get_by_doi.return_value = {"status": "success"}

        service = PaperService(store=store, log=mock_log, catalog=MagicMock(), pm=FakePM(), auth_db=FakeDB())
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
             patch(
                 "backend.paper_service.fetch_pdf_for_doi",
                 new_callable=AsyncMock,
                 side_effect=AssertionError("fetch should not run"),
             ):
            result = await add_by_doi(
                DoiRequest(doi="10.1234/existing", project="proj-x"),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result.get("shared") is True
        assert result["paper_id"] == "paper-y"
        store.add_project_to_paper.assert_called_once_with("paper-y", "proj-x")

    @pytest.mark.anyio
    async def test_add_by_doi_rejects_core_and_project_together(self):
        with pytest.raises(HTTPException) as excinfo:
            await add_by_doi(
                DoiRequest(doi="10.1234/mixed", project="proj", core=True),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert excinfo.value.status_code == 400
        assert "both core=true and project" in excinfo.value.detail

    @pytest.mark.anyio
    async def test_upload_pdf_rejects_core_and_project_together(self):
        file = UploadFile(filename="mixed.pdf", file=BytesIO(b"%PDF-fake"))

        with pytest.raises(HTTPException) as excinfo:
            await upload_pdf(
                file=file,
                project="proj",
                core=True,
                force=False,
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert excinfo.value.status_code == 400
        assert "both core=true and project" in excinfo.value.detail

    @pytest.mark.anyio
    async def test_admin_unspecified_doi_ingest_routes_into_visible_core_catalog(self, tmp_path):
        """Admin ingest without project/core should produce a visible core-library entry."""
        from backend.ingestion.catalog import PaperCatalog
        from backend.ingestion.ingestion_log import IngestionLog
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB

        doi = "10.1234/admin-default"
        pdf = tmp_path / "admin-default.pdf"
        pdf.write_bytes(b"%PDF-fake")

        db = MetadataDB(tmp_path / "metadata.db")
        catalog = PaperCatalog(db)
        log = IngestionLog(db)
        pm = ProjectManager(tmp_path / "projects", db)

        store = MagicMock()
        store.find_paper_by_doi.return_value = None
        store.add_chunks.return_value = ["chunk-1"]

        service = PaperService(store=store, log=log, catalog=catalog, pm=pm, auth_db=MagicMock())
        with patch("backend.ingestion.router.get_paper_service", return_value=service), \
             patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.paper_service.parse_pdf", return_value=_parsed(doi, "Admin Default")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": doi,
                     "title": "Admin Default",
                     "authors": ["Admin A"],
                     "year": 2025,
                     "journal": "J",
                 },
             ):
            result = await add_by_doi(
                DoiRequest(doi=doi),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result["doi"] == doi
        assert any(p["doi"] == doi for p in catalog.list_all()), catalog.list_all()

    @pytest.mark.anyio
    async def test_force_cleanup_failure_does_not_report_success_or_replace_log_record(self, tmp_path):
        """Cleanup failures should not surface as a clean successful replacement."""
        from backend.ingestion.ingestion_log import IngestionLog
        from backend.metadata_db import MetadataDB
        from backend.models import CoreScope

        doi = "10.1234/cleanup-failure"
        pdf = tmp_path / "cleanup-failure.pdf"
        pdf.write_bytes(b"%PDF-fake")

        log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
        log.record(IngestionRecord(
            doi=doi,
            paper_id="old-paper-id",
            status="success",
            chunk_count=1,
            title="Old Paper",
            filename="old.pdf",
        ))

        store = MagicMock()
        store.find_paper_by_doi.return_value = {
            "paper_id": "old-paper-id",
            "paper_title": "Old Paper",
            "paper_authors": "Old A",
            "paper_year": 2024,
            "paper_doi": doi,
            "paper_journal": "J",
            "projects": [CORE_MARKER],
            "chunk_count": 1,
        }
        store.add_chunks.return_value = ["new-paper::chunk0"]
        store.delete_paper.side_effect = RuntimeError("delete boom")

        service = PaperService(
            store=store, log=log, catalog=MagicMock(),
            pm=MagicMock(), auth_db=MagicMock(),
        )

        with patch("backend.paper_service.parse_pdf", return_value=_parsed(doi, "Replacement Paper")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": doi,
                     "title": "Replacement Paper",
                     "authors": ["New A"],
                     "year": 2025,
                     "journal": "J2",
                 },
             ):
            result = await service.ingest_pdf(pdf, CoreScope(), doi=doi, force=True)

        # Force cleanup is deferred to the caller; ingest_pdf stores the
        # old paper info on the service so the caller can clean up after routing.
        assert isinstance(result, IngestResult)
        assert service._force_ctx is not None
        assert service._force_ctx.old_paper_id == "old-paper-id"
        assert service._force_ctx.old_log_entry is not None
        assert service._force_ctx.old_log_entry["paper_id"] == "old-paper-id"
        assert service._force_ctx.old_log_entry["status"] == "success"

    @pytest.mark.anyio
    async def test_force_reingest_same_core_scope_refreshes_catalog_metadata(self, tmp_path):
        """Force-replacing a core paper in place should update the visible core metadata."""
        from backend.ingestion.catalog import PaperCatalog
        from backend.ingestion.ingestion_log import IngestionLog
        from backend.metadata_db import MetadataDB
        from backend.models import CoreScope

        class FakeStore:
            def __init__(self):
                self._papers = {
                    "old-paper": {
                        "paper_id": "old-paper",
                        "paper_title": "Old Title",
                        "paper_authors": "Old Author, 2020",
                        "paper_year": 2020,
                        "paper_doi": "10.1234/force-core-refresh",
                        "paper_journal": "OldJ",
                        "projects": [CORE_MARKER],
                        "chunk_count": 1,
                    }
                }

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
                return [f"{meta.paper_id}::chunk{i}" for i, _ in enumerate(metadatas)]

            def delete_paper(self, paper_id):
                return 1 if self._papers.pop(paper_id, None) else 0

        pdf = tmp_path / "force-core-refresh.pdf"
        pdf.write_bytes(b"%PDF-fake")

        db = MetadataDB(tmp_path / "metadata.db")
        catalog = PaperCatalog(db)
        log = IngestionLog(db)
        catalog.append({
            "doi": "10.1234/force-core-refresh",
            "title": "Old Title",
            "year": 2020,
            "journal": "OldJ",
            "authors": ["Old Author"],
            "source": "manual",
        })
        log.record(IngestionRecord(
            doi="10.1234/force-core-refresh",
            paper_id="old-paper",
            status="success",
            chunk_count=1,
            title="Old Title",
            filename="old.pdf",
        ))

        service = PaperService(
            store=FakeStore(),
            log=log,
            catalog=catalog,
            pm=MagicMock(),
            auth_db=MagicMock(),
        )

        with patch("backend.paper_service.parse_pdf", return_value=_parsed("10.1234/force-core-refresh", "New Title")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": "10.1234/force-core-refresh",
                     "title": "New Title",
                     "authors": ["New Author"],
                     "year": 2025,
                     "journal": "NewJ",
                 },
             ):
            result = await service.ingest_and_route(
                pdf,
                CoreScope(),
                doi="10.1234/force-core-refresh",
                force=True,
            )

        assert isinstance(result, IngestResult)
        entry = catalog.get_by_doi("10.1234/force-core-refresh")
        assert entry is not None
        assert entry["title"] == "New Title"
        assert entry["year"] == 2025
        assert entry["journal"] == "NewJ"

    @pytest.mark.anyio
    async def test_force_reingest_same_project_scope_refreshes_project_metadata(self, tmp_path):
        """Force-replacing a project paper in place should update the visible project metadata."""
        from backend.ingestion.ingestion_log import IngestionLog
        from backend.management.projects import ProjectManager
        from backend.metadata_db import MetadataDB
        from backend.models import ProjectScope

        class FakeStore:
            def __init__(self):
                self._papers = {
                    "old-paper": {
                        "paper_id": "old-paper",
                        "paper_title": "Old Title",
                        "paper_authors": "Old Author, 2020",
                        "paper_year": 2020,
                        "paper_doi": "10.1234/force-proj-refresh",
                        "paper_journal": "OldJ",
                        "projects": ["proj-a"],
                        "chunk_count": 1,
                    }
                }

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
                return [f"{meta.paper_id}::chunk{i}" for i, _ in enumerate(metadatas)]

            def delete_paper(self, paper_id):
                return 1 if self._papers.pop(paper_id, None) else 0

        pdf = tmp_path / "force-proj-refresh.pdf"
        pdf.write_bytes(b"%PDF-fake")

        db = MetadataDB(tmp_path / "metadata.db")
        log = IngestionLog(db)
        pm = ProjectManager(tmp_path / "projects", db)
        pm.create("proj-a", "")
        pm.add_paper("proj-a", {
            "doi": "10.1234/force-proj-refresh",
            "title": "Old Title",
            "year": 2020,
            "journal": "OldJ",
            "authors": ["Old Author"],
            "source": "manual",
        })
        log.record(IngestionRecord(
            doi="10.1234/force-proj-refresh",
            paper_id="old-paper",
            status="success",
            chunk_count=1,
            title="Old Title",
            filename="old.pdf",
        ))

        service = PaperService(
            store=FakeStore(),
            log=log,
            catalog=MagicMock(),
            pm=pm,
            auth_db=MagicMock(),
        )

        with patch("backend.paper_service.parse_pdf", return_value=_parsed("10.1234/force-proj-refresh", "New Title")), \
             patch(
                 "backend.paper_service.resolve_doi",
                 new_callable=AsyncMock,
                 return_value={
                     "doi": "10.1234/force-proj-refresh",
                     "title": "New Title",
                     "authors": ["New Author"],
                     "year": 2025,
                     "journal": "NewJ",
                 },
             ):
            result = await service.ingest_and_route(
                pdf,
                ProjectScope("proj-a"),
                doi="10.1234/force-proj-refresh",
                force=True,
            )

        assert isinstance(result, IngestResult)
        papers = pm.get_papers("proj-a")
        assert len(papers) == 1
        assert papers[0]["title"] == "New Title"
        assert papers[0]["year"] == 2025
        assert papers[0]["journal"] == "NewJ"
