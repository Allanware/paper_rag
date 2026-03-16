import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from backend.ingestion.ingestion_log import IngestionLog
from backend.ingestion.parser import ParsedDocument
from backend.metadata_db import MetadataDB
from backend.models import (
    CoreScope,
    DuplicateResult,
    IngestResult,
    IngestionError,
    IngestionRecord,
    MovedToCoreResult,
    ProjectScope,
    SharedResult,
)
from backend.paper_service import PaperService


def _mock_parsed(title="Test Paper", doi="10.1234/test"):
    return ParsedDocument(
        title=title,
        sections=[
            {"text": "We performed fluorescence imaging.", "section_path": "Methods", "chunk_type": "text"},
            {"text": "Results showed improvement.", "section_path": "Results", "chunk_type": "text"},
        ],
        metadata={"doi": doi} if doi else {},
    )


class FakeStore:
    """In-memory store for duplicate-detection tests."""
    def __init__(self):
        self._papers: dict[str, dict] = {}  # paper_id -> metadata
        self.add_calls = 0

    def find_paper_by_doi(self, doi):
        for p in self._papers.values():
            if p.get("paper_doi") == doi:
                return p
        return None

    def add_chunks(self, texts, metadatas):
        self.add_calls += 1
        paper_id = metadatas[0].paper_id
        self._papers[paper_id] = {
            "paper_id": paper_id,
            "paper_title": metadatas[0].paper_title,
            "paper_authors": metadatas[0].paper_authors,
            "paper_year": metadatas[0].paper_year,
            "paper_doi": metadatas[0].paper_doi,
            "paper_journal": metadatas[0].paper_journal,
            "projects": metadatas[0].projects,
            "chunk_count": len(metadatas),
        }
        return [f"{m.paper_id}::chunk{m.chunk_index}" for m in metadatas]

    def add_project_to_paper(self, paper_id, project):
        if paper_id in self._papers:
            if project not in self._papers[paper_id]["projects"]:
                self._papers[paper_id]["projects"].append(project)
            return self._papers[paper_id]["chunk_count"]
        return 0

    def move_paper_to_core(self, paper_id):
        if paper_id in self._papers:
            self._papers[paper_id]["projects"] = ["__core__"]
            return self._papers[paper_id]["chunk_count"]
        return 0

    def remove_project_from_paper(self, paper_id, project):
        if paper_id in self._papers:
            projs = self._papers[paper_id]["projects"]
            if project in projs:
                projs.remove(project)
            return self._papers[paper_id]["chunk_count"]
        return 0

    def delete_paper(self, paper_id):
        return 1 if self._papers.pop(paper_id, None) else 0


class FakeCatalog:
    def append(self, entry): pass
    def remove(self, doi): pass


class FakeProjectManager:
    def get(self, name): return {"name": name}
    def add_paper(self, project, entry): pass
    def remove_paper_from_all(self, doi): pass


class FakeAuthDB:
    def is_project_member(self, project, user_id): return True


def _make_service(store=None, log=None, tmp_path=None):
    if store is None:
        store = FakeStore()
    if log is None:
        log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
    return PaperService(
        store=store,
        log=log,
        catalog=FakeCatalog(),
        pm=FakeProjectManager(),
        auth_db=FakeAuthDB(),
    ), store, log


@pytest.mark.anyio
async def test_duplicate_doi_returns_existing(tmp_path):
    service, store, log = _make_service(tmp_path=tmp_path)

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/test")
        assert isinstance(result1, IngestResult)
        assert result1.chunks > 0

        result2 = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/test")
        assert isinstance(result2, DuplicateResult)
        assert result2.paper_id == result1.paper_id


@pytest.mark.anyio
async def test_force_reingest_replaces_paper(tmp_path):
    service, store, log = _make_service(tmp_path=tmp_path)

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/test")
        assert isinstance(result1, IngestResult)
        first_id = result1.paper_id

        result2 = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/test", force=True)
        assert isinstance(result2, IngestResult)
        assert result2.paper_id != first_id
        assert result2.chunks > 0


@pytest.mark.anyio
async def test_no_doi_returns_error(tmp_path):
    """PDFs without a discoverable DOI should fail with a clear error."""
    service, store, log = _make_service(tmp_path=tmp_path)

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed(doi=None)), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, side_effect=Exception("no doi")):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result = await service.ingest_pdf(pdf, CoreScope())
        assert isinstance(result, IngestionError)
        assert result.chunks == 0
        assert "DOI" in result.error


@pytest.mark.anyio
async def test_scenario1_core_paper_added_to_project(tmp_path):
    """Paper in core, attempt to add to project -> rejected with helpful message."""
    service, store, log = _make_service(tmp_path=tmp_path)

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/test")
        assert isinstance(result1, IngestResult)
        assert result1.chunks > 0

        result2 = await service.ingest_pdf(pdf, ProjectScope("my-project"), doi="10.1234/test")
        assert isinstance(result2, DuplicateResult)
        assert result2.duplicate_location == "core"
        assert "Core Library" in result2.message


@pytest.mark.anyio
async def test_scenario2_project_paper_moved_to_core(tmp_path):
    """Paper in project, attempt to add to core -> auto-move to core."""
    service, store, log = _make_service(tmp_path=tmp_path)

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await service.ingest_and_route(pdf, ProjectScope("proj-y"), doi="10.1234/test")
        assert isinstance(result1, IngestResult)
        assert result1.chunks > 0

        result2 = await service.ingest_and_route(pdf, CoreScope(), doi="10.1234/test")
        assert isinstance(result2, MovedToCoreResult)
        assert "proj-y" in result2.message
        assert "Core Library" in result2.message


@pytest.mark.anyio
async def test_scenario3_project_paper_shared_to_another(tmp_path):
    """Paper in project Y, add to project X -> shared without re-ingestion."""
    service, store, log = _make_service(tmp_path=tmp_path)

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await service.ingest_and_route(pdf, ProjectScope("proj-y"), doi="10.1234/test")
        assert isinstance(result1, IngestResult)
        assert result1.chunks > 0

        result2 = await service.ingest_and_route(pdf, ProjectScope("proj-x"), doi="10.1234/test")
        assert isinstance(result2, SharedResult)
        assert result2.paper_id == result1.paper_id
        assert "proj-x" in result2.message


@pytest.mark.anyio
async def test_scenario2_multi_project_paper_moved_to_core(tmp_path):
    """Paper in projects X and Y, attempt to add to core -> auto-move, message lists both."""
    service, store, log = _make_service(tmp_path=tmp_path)

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await service.ingest_and_route(pdf, ProjectScope("proj-y"), doi="10.1234/test")
        assert isinstance(result1, IngestResult)
        assert result1.chunks > 0

        result2 = await service.ingest_and_route(pdf, ProjectScope("proj-x"), doi="10.1234/test")
        assert isinstance(result2, SharedResult)

        result3 = await service.ingest_and_route(pdf, CoreScope(), doi="10.1234/test")
        assert isinstance(result3, MovedToCoreResult)
        assert "proj-y" in result3.message
        assert "proj-x" in result3.message


@pytest.mark.anyio
async def test_concurrent_ingest_rejects_second_claimant_before_expensive_work(tmp_path):
    """A concurrent ingest for the same DOI should be rejected by try_claim().

    This exercises the end-to-end flow: the first worker claims the DOI
    and blocks in metadata resolution, while the second worker reaches the
    claim step and must return a duplicate response without parsing or indexing.
    """
    store = FakeStore()
    log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
    service = PaperService(
        store=store, log=log, catalog=FakeCatalog(),
        pm=FakeProjectManager(), auth_db=FakeAuthDB(),
    )

    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

    first_started = asyncio.Event()
    allow_first_to_finish = asyncio.Event()

    async def slow_resolve(doi):
        first_started.set()
        await allow_first_to_finish.wait()
        return {
            "doi": doi,
            "authors": ["Test A"],
            "year": 2024,
            "journal": "J",
        }

    with patch("backend.paper_service.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.paper_service.resolve_doi", new_callable=AsyncMock, side_effect=slow_resolve) as mock_resolve:
        first_task = asyncio.create_task(service.ingest_pdf(pdf, CoreScope(), doi="10.1234/test"))
        await first_started.wait()

        second_result = await service.ingest_pdf(pdf, CoreScope(), doi="10.1234/test")
        allow_first_to_finish.set()
        first_result = await first_task

    assert isinstance(first_result, IngestResult)
    assert first_result.chunks > 0
    assert isinstance(second_result, DuplicateResult)
    assert "already being ingested" in second_result.message
    assert mock_resolve.await_count == 1
    assert store.add_calls == 1

    final_record = log.get_by_doi("10.1234/test")
    assert final_record is not None
    assert final_record["status"] == "success"
    assert final_record["paper_id"] == first_result.paper_id


def test_stale_in_progress_claim_can_be_reclaimed(tmp_path):
    """A stale in_progress claim should be reclaimable after worker death."""
    db = MetadataDB(tmp_path / "metadata.db")
    log = IngestionLog(db)
    log.record(IngestionRecord(
        doi="10.1234/stuck-claim",
        paper_id="",
        status="in_progress",
        chunk_count=0,
        title="",
        filename="",
    ))
    stale_time = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with db._lock:
        db._conn.execute(
            "UPDATE ingestion_records SET timestamp = ? WHERE key = ?",
            (stale_time, "10.1234/stuck-claim"),
        )
        db._conn.commit()

    assert log.try_claim("10.1234/stuck-claim") is True


def test_stale_force_lock_can_be_reclaimed(tmp_path):
    """A stale force lock should be reclaimable after worker death."""
    db = MetadataDB(tmp_path / "metadata.db")
    log = IngestionLog(db)

    assert log.force_claim("10.1234/stuck-force") is True
    stale_time = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with db._lock:
        db._conn.execute(
            "UPDATE force_locks SET claimed_at = ? WHERE doi_lower = ?",
            (stale_time, "10.1234/stuck-force"),
        )
        db._conn.commit()

    assert log.force_claim("10.1234/stuck-force") is True
