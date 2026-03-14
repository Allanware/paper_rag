from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from backend.ingestion.ingestion_log import IngestionLog
from backend.ingestion.parser import ParsedDocument
from backend.ingestion.router import add_by_doi
from backend.management.router import delete_paper
from backend.metadata_db import MetadataDB


def _parsed(doi: str, title: str) -> ParsedDocument:
    return ParsedDocument(
        title=title,
        sections=[{"text": "Body text", "section_path": "Body", "chunk_type": "text"}],
        metadata={"doi": doi},
    )


class TestIngestionErrorRegressions:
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
             patch("backend.ingestion.router.fetch_pdf_for_doi", new_callable=AsyncMock, return_value=pdf), \
             patch("backend.ingestion.router.parse_pdf", return_value=_parsed(doi, "Paper")), \
             patch(
                 "backend.ingestion.router.resolve_doi",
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
