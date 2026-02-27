import logging
from unittest.mock import MagicMock

import pytest

from backend.ingestion.bm25_index import BM25Index
from backend.ingestion.store import DocumentStore
from backend.models import CORE_MARKER, ChunkMetadata


def _make_meta(paper_id: str, idx: int, doi: str = "") -> ChunkMetadata:
    return ChunkMetadata(
        paper_id=paper_id,
        paper_title="Test Paper",
        paper_authors="Test et al., 2024",
        paper_year=2024,
        section_path="Methods",
        chunk_type="text",
        chunk_index=idx,
        projects=[CORE_MARKER],
        paper_doi=doi,
    )


def test_bm25_failure_rolls_back_chromadb(tmp_path):
    bm25 = BM25Index(persist_path=tmp_path / "bm25.json")
    store = DocumentStore(chroma_dir=tmp_path / "chroma", bm25_index=bm25)

    # Make BM25.add raise an exception
    bm25.add = MagicMock(side_effect=RuntimeError("BM25 disk full"))

    with pytest.raises(RuntimeError, match="BM25 disk full"):
        store.add_chunks(
            ["test chunk text"],
            [_make_meta("p1", 0)],
        )

    # ChromaDB should have been rolled back
    results = store.search("test chunk", top_k=5)
    assert len(results) == 0


def test_bm25_and_rollback_both_fail(tmp_path, caplog):
    bm25 = BM25Index(persist_path=tmp_path / "bm25.json")
    store = DocumentStore(chroma_dir=tmp_path / "chroma", bm25_index=bm25)

    bm25.add = MagicMock(side_effect=RuntimeError("BM25 broke"))

    # Also make ChromaDB delete fail
    original_delete = store._collection.delete
    store._collection.delete = MagicMock(side_effect=RuntimeError("ChromaDB delete failed"))

    with caplog.at_level(logging.CRITICAL), \
         pytest.raises(RuntimeError, match="BM25 broke"):
        store.add_chunks(
            ["test chunk"],
            [_make_meta("p1", 0)],
        )

    assert "diverged" in caplog.text.lower()

    # Restore delete for cleanup
    store._collection.delete = original_delete


def test_delete_paper_bm25_failure_still_deletes_chromadb(tmp_path, caplog):
    bm25 = BM25Index(persist_path=tmp_path / "bm25.json")
    store = DocumentStore(chroma_dir=tmp_path / "chroma", bm25_index=bm25)

    store.add_chunks(
        ["chunk a", "chunk b"],
        [_make_meta("p1", 0), _make_meta("p1", 1)],
    )

    # Make BM25 delete fail
    bm25.delete_by_prefix = MagicMock(side_effect=RuntimeError("BM25 delete failed"))

    with caplog.at_level(logging.ERROR):
        count = store.delete_paper("p1")

    assert count == 2
    # ChromaDB chunks should be gone
    results = store.search("chunk", top_k=5)
    assert len(results) == 0
    assert "bm25 delete failed" in caplog.text.lower()


def test_find_paper_by_doi(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(
        ["chunk about FLIM"],
        [_make_meta("p1", 0, doi="10.1234/test")],
    )
    result = store.find_paper_by_doi("10.1234/test")
    assert result is not None
    assert result["paper_id"] == "p1"
    assert result["chunk_count"] == 1


def test_find_paper_by_doi_not_found(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    assert store.find_paper_by_doi("10.9999/nonexistent") is None


def test_find_paper_by_doi_empty_string(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    assert store.find_paper_by_doi("") is None
