from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from backend.ingestion.dependencies import get_catalog, get_ingestion_log, get_project_manager, reset
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import _ingest_pdf, add_by_doi
from backend.management.router import _build_paper_list
from backend.models import CORE_MARKER, IngestionRecord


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

        with patch("backend.ingestion.router.get_store", return_value=store), \
             patch("backend.ingestion.router.get_ingestion_log", return_value=log), \
             patch("backend.ingestion.router.get_catalog", return_value=FakeCatalog()), \
             patch("backend.ingestion.router.get_project_manager", return_value=FakeProjectManager()), \
             patch("backend.ingestion.router.parse_pdf", return_value=parsed), \
             patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, side_effect=slow_resolve):
            # First call grabs the force lock and blocks in resolve_doi
            first_task = asyncio.create_task(_ingest_pdf(pdf, doi="10.1234/race", force=True))
            await first_started.wait()

            # Second call should be blocked by the force lock
            second_result = await _ingest_pdf(pdf, doi="10.1234/race", force=True)

            # Let first finish
            allow_first_to_finish.set()
            first_result = await first_task

        successes = [r for r in (first_result, second_result) if not r.get("duplicate") and not r.get("error")]
        duplicates = [r for r in (first_result, second_result) if r.get("duplicate")]

        assert len(successes) == 1, (first_result, second_result)
        assert len(duplicates) == 1, (first_result, second_result)
        assert "already being re-ingested" in duplicates[0]["message"]
        assert len(store.added) == 1
        assert store.deleted == ["old-paper-id"]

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

        with patch("backend.ingestion.router.get_auth_db", return_value=mock_db), \
             patch("backend.ingestion.router.get_store", return_value=mock_store), \
             patch("backend.ingestion.router.get_ingestion_log", return_value=mock_log), \
             patch("backend.ingestion.router.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.ingestion.router.parse_pdf", return_value=_parsed("10.1234/force", "Replacement")), \
             patch(
                 "backend.ingestion.router.resolve_doi",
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
                    {"doi": "10.1234/force", "project": "force-proj", "force": True},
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

        with patch("backend.ingestion.router.get_store", return_value=mock_store), \
             patch("backend.ingestion.router.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.ingestion.router.parse_pdf", return_value=_parsed(doi, "New Project Copy")), \
             patch(
                 "backend.ingestion.router.resolve_doi",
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
                {"doi": doi, "project": "force-proj", "force": True},
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result["doi"] == doi

        core_papers = _build_paper_list(scope="core")
        assert all(p["paper_doi"] != doi for p in core_papers), core_papers
