import json
from dataclasses import asdict

from backend.ingestion.store import DocumentStore
from backend.models import ChunkMetadata


def _make_meta(paper_id: str, idx: int, projects: list[str] | None = None) -> ChunkMetadata:
    return ChunkMetadata(
        paper_id=paper_id,
        paper_title="Test Paper",
        paper_authors="Test et al., 2024",
        paper_year=2024,
        section_path="Methods",
        chunk_type="text",
        chunk_index=idx,
        projects=json.dumps(projects or []),
    )


def test_add_and_search(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    texts = ["fluorescence lifetime imaging of cells", "protein expression analysis"]
    metas = [_make_meta("p1", 0), _make_meta("p1", 1)]
    store.add_chunks(texts, metas)
    results = store.search("fluorescence lifetime", top_k=1)
    assert len(results) == 1
    assert "fluorescence" in results[0].text


def test_search_with_project_filter(tmp_path):
    """Project scope returns core papers + project papers, excludes other projects."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(
        ["FLIM for cancer research", "protein folding core", "unrelated other project"],
        [
            _make_meta("p1", 0, ["flim-review"]),   # project paper
            _make_meta("p2", 0),                      # core paper (projects=[])
            _make_meta("p3", 0, ["other"]),           # other project paper
        ],
    )
    results = store.search("research", top_k=5, project="flim-review")
    result_ids = {r.metadata["paper_id"] for r in results}
    # Should include project paper and core paper, but not other project
    assert "p1" in result_ids, "project paper should be included"
    assert "p2" in result_ids, "core paper should be included in project scope"
    assert "p3" not in result_ids, "other project paper should be excluded"


def test_search_core_only(tmp_path):
    """Core scope returns only core papers, excludes all project papers."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(
        ["core paper about FLIM", "project paper about FLIM"],
        [
            _make_meta("p1", 0),                      # core paper
            _make_meta("p2", 0, ["flim-review"]),     # project paper
        ],
    )
    results = store.search("FLIM", top_k=5, core_only=True)
    result_ids = {r.metadata["paper_id"] for r in results}
    assert "p1" in result_ids, "core paper should be included"
    assert "p2" not in result_ids, "project paper should be excluded from core scope"


def test_delete_paper(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(["chunk a", "chunk b"], [_make_meta("p1", 0), _make_meta("p1", 1)])
    count = store.delete_paper("p1")
    assert count == 2
    results = store.search("chunk", top_k=5)
    assert len(results) == 0


def test_list_papers(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(
        ["a", "b", "c"],
        [_make_meta("p1", 0, ["proj"]), _make_meta("p1", 1, ["proj"]), _make_meta("p2", 0, ["proj"])],
    )
    papers = store.list_papers()
    assert len(papers) == 2
    p1 = next(p for p in papers if p["paper_id"] == "p1")
    assert p1["chunk_count"] == 2
