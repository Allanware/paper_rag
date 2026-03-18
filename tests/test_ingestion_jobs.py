from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import DoiRequest, add_by_doi, get_job_status, upload_pdf
from backend.metadata_db import MetadataDB
from backend.models import (
    CoreScope,
    IngestResult,
    IngestionError,
    IngestionRecord,
    ProjectScope,
)
from backend.paper_service import PaperService


def _parsed(doi: str, title: str) -> ParsedDocument:
    return ParsedDocument(
        title=title,
        sections=[{"text": "Body text", "section_path": "Body", "chunk_type": "text"}],
        metadata={"doi": doi},
    )


class _FakeStore:
    def __init__(self):
        self._papers: dict[str, dict] = {}

    def find_paper_by_doi(self, doi: str):
        for p in self._papers.values():
            if p.get("paper_doi") == doi:
                return p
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


class _FakeCatalog:
    def append(self, entry):
        pass

    def remove(self, doi):
        pass


class _FakePM:
    def add_paper(self, project, entry):
        pass

    def remove_paper(self, project, doi):
        pass

    def get(self, name):
        return {"name": name}

    def get_paper_dois(self, name):
        return []


class _FakeAuthDB:
    def is_project_member(self, project, user_id):
        return True


# ─── MetadataDB job methods ──────────────────────────────────────

class TestMetadataDBJobs:
    def test_job_create_and_get(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("job-1")
        job = db.job_get("job-1")
        assert job is not None
        assert job["status"] == "pending"
        assert job["stages"]["fetch"] == "pending"
        assert job["stages"]["parse"] == "pending"
        assert job["stages"]["embed"] == "pending"
        assert job["stages"]["route"] == "pending"
        assert job["result"] is None
        assert job["error"] is None

    def test_job_get_nonexistent(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        assert db.job_get("nope") is None

    def test_job_update_stage(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("job-2")
        db.job_update_stage("job-2", "fetch", "in_progress")
        job = db.job_get("job-2")
        assert job["status"] == "running"
        assert job["stages"]["fetch"] == "in_progress"
        assert job["stages"]["parse"] == "pending"

    def test_job_update_stage_invalid(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("job-3")
        with pytest.raises(ValueError, match="Invalid stage"):
            db.job_update_stage("job-3", "bogus", "in_progress")

    def test_job_complete(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("job-4")
        result = {"paper_id": "p1", "title": "T", "chunks": 10}
        db.job_complete("job-4", json.dumps(result))
        job = db.job_get("job-4")
        assert job["status"] == "completed"
        assert job["result"] == result

    def test_job_fail(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("job-5")
        db.job_fail("job-5", "something broke")
        job = db.job_get("job-5")
        assert job["status"] == "failed"
        assert job["error"] == "something broke"

    def test_job_cleanup_stale(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("stale-1")
        db.job_update_stage("stale-1", "fetch", "in_progress")
        # Manually backdate the updated_at to make it stale
        db._conn.execute(
            "UPDATE ingestion_jobs SET updated_at = '2020-01-01T00:00:00' WHERE job_id = 'stale-1'"
        )
        db._conn.commit()

        count = db.job_cleanup_stale()
        assert count == 1

        job = db.job_get("stale-1")
        assert job["status"] == "failed"
        assert "crashed" in job["error"].lower()

    def test_job_cleanup_stale_ignores_completed(self, tmp_path):
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("done-1")
        db.job_complete("done-1", json.dumps({"ok": True}))
        # Backdate
        db._conn.execute(
            "UPDATE ingestion_jobs SET updated_at = '2020-01-01T00:00:00' WHERE job_id = 'done-1'"
        )
        db._conn.commit()

        count = db.job_cleanup_stale()
        assert count == 0
        assert db.job_get("done-1")["status"] == "completed"


# ─── on_stage callback fires at correct boundaries ───────────────

class TestOnStageCallback:
    @pytest.mark.anyio
    async def test_on_stage_fires_for_successful_ingest(self, tmp_path):
        """on_stage should fire fetch→parse→embed→route transitions for a successful DOI ingest."""
        doi = "10.1234/test-stages"
        db = MetadataDB(tmp_path / "metadata.db")
        from backend.ingestion.ingestion_log import IngestionLog
        log = IngestionLog(db)

        store = _FakeStore()
        service = PaperService(
            store=store,
            log=log,
            catalog=_FakeCatalog(),
            pm=_FakePM(),
            auth_db=_FakeAuthDB(),
        )

        stage_calls: list[tuple[str, str]] = []

        def on_stage(stage: str, status: str):
            stage_calls.append((stage, status))

        parsed = _parsed(doi, "Test Paper")
        with patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=Path("/tmp/fake.pdf")), \
             patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, return_value={"title": "Test Paper", "authors": ["A"], "year": 2024, "journal": "J", "doi": doi}), \
             patch("backend.paper_service.parse_pdf", return_value=parsed), \
             patch("backend.paper_service.chunk_sections", return_value=[{"text": "chunk", "section_path": "Body", "chunk_type": "text"}]):
            result = await service.ingest_and_route(
                None, CoreScope(), doi=doi, on_stage=on_stage,
            )

        assert isinstance(result, IngestResult)
        # Should have: fetch in_progress, fetch done, parse in_progress, parse done,
        # embed in_progress, embed done, route in_progress, route done
        stages_seen = [s for s, _ in stage_calls]
        statuses_seen = [st for _, st in stage_calls]
        assert "fetch" in stages_seen
        assert "parse" in stages_seen
        assert "embed" in stages_seen
        assert "route" in stages_seen
        assert statuses_seen[-1] == "done"  # last stage completes
        # Verify progression: each stage should have in_progress then done
        for stage_name in ["fetch", "parse", "embed", "route"]:
            transitions = [st for s, st in stage_calls if s == stage_name]
            assert transitions == ["in_progress", "done"], f"{stage_name}: {transitions}"

    @pytest.mark.anyio
    async def test_on_stage_fires_failed_for_fetch_error(self, tmp_path):
        """on_stage should fire fetch→failed when PDF fetch fails."""
        doi = "10.1234/fetch-fail"
        db = MetadataDB(tmp_path / "metadata.db")
        from backend.ingestion.ingestion_log import IngestionLog
        log = IngestionLog(db)

        store = _FakeStore()
        service = PaperService(
            store=store,
            log=log,
            catalog=_FakeCatalog(),
            pm=_FakePM(),
            auth_db=_FakeAuthDB(),
        )

        stage_calls: list[tuple[str, str]] = []

        with patch("backend.paper_service.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=None):
            result = await service.ingest_and_route(
                None, CoreScope(), doi=doi,
                on_stage=lambda s, st: stage_calls.append((s, st)),
            )

        assert isinstance(result, IngestionError)
        assert ("fetch", "in_progress") in stage_calls
        assert ("fetch", "failed") in stage_calls


# ─── Router endpoints return job_id ──────────────────────────────

class TestRouterJobEndpoints:
    @pytest.mark.anyio
    async def test_add_by_doi_returns_job_id(self, tmp_path):
        """POST /papers/doi should return a job_id immediately."""
        db = MetadataDB(tmp_path / "metadata.db")

        mock_service = MagicMock()
        mock_service.resolve_and_authorize.return_value = CoreScope()

        with patch("backend.ingestion.router.get_paper_service", return_value=mock_service), \
             patch("backend.ingestion.router.get_metadata_db", return_value=db), \
             patch("backend.ingestion.router.extract_doi", return_value="10.1234/test"), \
             patch("asyncio.create_task"):  # Don't actually run the background task
            result = await add_by_doi(
                DoiRequest(doi="10.1234/test"),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert "job_id" in result
        # Job should exist in the DB
        job = db.job_get(result["job_id"])
        assert job is not None
        assert job["status"] == "pending"

    @pytest.mark.anyio
    async def test_get_job_status_returns_stages(self, tmp_path):
        """GET /papers/jobs/{id} should return stage progress."""
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("test-job")
        db.job_update_stage("test-job", "fetch", "done")
        db.job_update_stage("test-job", "parse", "in_progress")

        with patch("backend.ingestion.router.get_metadata_db", return_value=db):
            result = await get_job_status(
                "test-job",
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result["job_id"] == "test-job"
        assert result["status"] == "running"
        assert result["stages"]["fetch"] == "done"
        assert result["stages"]["parse"] == "in_progress"
        assert result["stages"]["embed"] == "pending"

    @pytest.mark.anyio
    async def test_get_job_status_404_for_missing(self, tmp_path):
        """GET /papers/jobs/{id} should 404 for nonexistent job."""
        db = MetadataDB(tmp_path / "metadata.db")

        with patch("backend.ingestion.router.get_metadata_db", return_value=db):
            with pytest.raises(Exception) as exc_info:
                await get_job_status(
                    "nonexistent",
                    user={"sub": 1, "username": "admin", "is_admin": True},
                )
            assert "404" in str(exc_info.value.status_code)

    @pytest.mark.anyio
    async def test_completed_job_has_result(self, tmp_path):
        """Completed job should include the serialized result."""
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("done-job")
        result_data = {"paper_id": "p1", "title": "Paper", "chunks": 5}
        db.job_complete("done-job", json.dumps(result_data))

        with patch("backend.ingestion.router.get_metadata_db", return_value=db):
            result = await get_job_status(
                "done-job",
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result["status"] == "completed"
        assert result["result"]["paper_id"] == "p1"
        assert result["result"]["chunks"] == 5

    @pytest.mark.anyio
    async def test_failed_job_has_error(self, tmp_path):
        """Failed job should include the error message."""
        db = MetadataDB(tmp_path / "metadata.db")
        db.job_create("fail-job")
        db.job_fail("fail-job", "PDF fetch failed")

        with patch("backend.ingestion.router.get_metadata_db", return_value=db):
            result = await get_job_status(
                "fail-job",
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert result["status"] == "failed"
        assert result["error"] == "PDF fetch failed"
