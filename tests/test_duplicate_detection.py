import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.ingestion.ingestion_log import IngestionLog
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import _ingest_pdf
from backend.metadata_db import MetadataDB


def _mock_parsed(title="Test Paper", doi="10.1234/test"):
    return ParsedDocument(
        title=title,
        sections=[
            {"text": "We performed fluorescence imaging.", "section_path": "Methods", "chunk_type": "text"},
            {"text": "Results showed improvement.", "section_path": "Results", "chunk_type": "text"},
        ],
        metadata={"doi": doi} if doi else {},
    )


@pytest.mark.anyio
async def test_duplicate_doi_returns_existing(tmp_path):
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await _ingest_pdf(pdf, doi="10.1234/test")
        assert result1["chunks"] > 0
        assert "duplicate" not in result1

        result2 = await _ingest_pdf(pdf, doi="10.1234/test")
        assert result2.get("duplicate") is True
        assert result2["paper_id"] == result1["paper_id"]


@pytest.mark.anyio
async def test_force_reingest_replaces_paper(tmp_path):
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result1 = await _ingest_pdf(pdf, doi="10.1234/test")
        first_id = result1["paper_id"]

        result2 = await _ingest_pdf(pdf, doi="10.1234/test", force=True)
        assert result2.get("duplicate") is not True
        assert result2["paper_id"] != first_id
        assert result2["chunks"] > 0


@pytest.mark.anyio
async def test_no_doi_returns_error(tmp_path):
    """PDFs without a discoverable DOI should fail with a clear error."""
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed(doi=None)), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, side_effect=Exception("no doi")):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        result = await _ingest_pdf(pdf)
        assert result["error"] is not None
        assert result["chunks"] == 0
        assert "DOI" in result["error"]


@pytest.mark.anyio
async def test_scenario1_core_paper_added_to_project(tmp_path):
    """Paper in core, attempt to add to project -> rejected with helpful message."""
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        # First: add to core (no project)
        result1 = await _ingest_pdf(pdf, doi="10.1234/test")
        assert result1["chunks"] > 0

        # Second: try to add to project
        result2 = await _ingest_pdf(pdf, project="my-project", doi="10.1234/test")
        assert result2.get("duplicate") is True
        assert result2.get("duplicate_location") == "core"
        assert "Core Library" in result2["message"]


@pytest.mark.anyio
async def test_scenario2_project_paper_moved_to_core(tmp_path):
    """Paper in project, attempt to add to core -> auto-move to core."""
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        # First: add to project
        result1 = await _ingest_pdf(pdf, project="proj-y", doi="10.1234/test")
        assert result1["chunks"] > 0

        # Second: add to core (no project) -> should auto-move
        result2 = await _ingest_pdf(pdf, doi="10.1234/test")
        assert result2.get("duplicate") is not True
        assert result2.get("moved_to_core") is True
        assert "proj-y" in result2["message"]
        assert "Core Library" in result2["message"]


@pytest.mark.anyio
async def test_scenario3_project_paper_shared_to_another(tmp_path):
    """Paper in project Y, add to project X -> shared without re-ingestion."""
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        # First: add to project Y
        result1 = await _ingest_pdf(pdf, project="proj-y", doi="10.1234/test")
        assert result1["chunks"] > 0

        # Second: add to project X -> should share
        result2 = await _ingest_pdf(pdf, project="proj-x", doi="10.1234/test")
        assert result2.get("duplicate") is not True
        assert result2.get("shared") is True
        assert result2["paper_id"] == result1["paper_id"]
        assert "proj-x" in result2["message"]


@pytest.mark.anyio
async def test_scenario2_multi_project_paper_moved_to_core(tmp_path):
    """Paper in projects X and Y, attempt to add to core -> auto-move, message lists both."""
    with patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, return_value={"doi": "10.1234/test", "authors": ["Test A"], "year": 2024, "journal": "J"}):
        pdf = tmp_path / "test.pdf"
        pdf.write_bytes(b"%PDF-" + b"x" * 100_000)

        # Add to project Y
        result1 = await _ingest_pdf(pdf, project="proj-y", doi="10.1234/test")
        assert result1["chunks"] > 0
        # Share to project X
        result2 = await _ingest_pdf(pdf, project="proj-x", doi="10.1234/test")
        assert result2.get("shared") is True

        # Now try to add to core -> should auto-move from both projects
        result3 = await _ingest_pdf(pdf, doi="10.1234/test")
        assert result3.get("moved_to_core") is True
        assert "proj-y" in result3["message"]
        assert "proj-x" in result3["message"]


@pytest.mark.anyio
async def test_concurrent_ingest_rejects_second_claimant_before_expensive_work(tmp_path):
    """A concurrent ingest for the same DOI should be rejected by try_claim().

    This exercises the end-to-end router flow: the first worker claims the DOI
    and blocks in metadata resolution, while the second worker reaches the
    claim step and must return a duplicate response without parsing or indexing.
    """

    class FakeStore:
        def __init__(self):
            self.add_calls = 0

        def find_paper_by_doi(self, doi):
            return None

        def add_chunks(self, texts, metadatas):
            self.add_calls += 1
            return [f"{m.paper_id}::chunk{m.chunk_index}" for m in metadatas]

    log = IngestionLog(MetadataDB(tmp_path / "metadata.db"))
    store = FakeStore()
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

    with patch("backend.ingestion.router.get_ingestion_log", return_value=log), \
         patch("backend.ingestion.router.get_store", return_value=store), \
         patch("backend.ingestion.router.parse_pdf", return_value=_mock_parsed()), \
         patch("backend.ingestion.router.resolve_doi", new_callable=AsyncMock, side_effect=slow_resolve) as mock_resolve:
        first_task = asyncio.create_task(_ingest_pdf(pdf, doi="10.1234/test"))
        await first_started.wait()

        second_result = await _ingest_pdf(pdf, doi="10.1234/test")
        allow_first_to_finish.set()
        first_result = await first_task

    assert first_result.get("duplicate") is not True
    assert first_result["chunks"] > 0
    assert second_result.get("duplicate") is True
    assert "already being ingested" in second_result["message"]
    assert mock_resolve.await_count == 1
    assert store.add_calls == 1

    final_record = log.get_by_doi("10.1234/test")
    assert final_record is not None
    assert final_record["status"] == "success"
    assert final_record["paper_id"] == first_result["paper_id"]
