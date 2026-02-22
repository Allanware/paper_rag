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
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(
        ["FLIM for cancer", "protein folding"],
        [_make_meta("p1", 0, ["flim-review"]), _make_meta("p2", 0, ["other"])],
    )
    results = store.search("cancer", top_k=5, project="flim-review")
    assert all("flim-review" in r.metadata.get("projects", "") for r in results)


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
