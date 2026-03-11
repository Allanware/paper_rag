import pytest

from backend.ingestion.store import DocumentStore
from backend.models import CORE_MARKER, ChunkMetadata


@pytest.fixture(scope="module")
def shared_embedder():
    """Load BGE-M3 once per module to avoid GPU OOM from repeated loads."""
    from backend.ingestion.embedder import Embedder
    return Embedder()


def _make_meta(paper_id: str, idx: int, projects: list[str] | None = None) -> ChunkMetadata:
    return ChunkMetadata(
        paper_id=paper_id,
        paper_title="Test Paper",
        paper_authors="Test et al., 2024",
        paper_year=2024,
        section_path="Methods",
        chunk_type="text",
        chunk_index=idx,
        projects=projects if projects is not None else [CORE_MARKER],
    )


def test_add_and_search(tmp_path, shared_embedder):
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    texts = ["fluorescence lifetime imaging of cells", "protein expression analysis"]
    metas = [_make_meta("p1", 0), _make_meta("p1", 1)]
    store.add_chunks(texts, metas)
    results = store.search("fluorescence lifetime", top_k=1)
    assert len(results) == 1
    assert "fluorescence" in results[0].text


def test_search_with_project_filter(tmp_path, shared_embedder):
    """Project scope returns core papers + project papers, excludes other projects."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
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


def test_search_core_only(tmp_path, shared_embedder):
    """Core scope returns only core papers, excludes all project papers."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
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


def test_delete_paper(tmp_path, shared_embedder):
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(["chunk a", "chunk b"], [_make_meta("p1", 0), _make_meta("p1", 1)])
    count = store.delete_paper("p1")
    assert count == 2
    results = store.search("chunk", top_k=5)
    assert len(results) == 0


def test_list_papers(tmp_path, shared_embedder):
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(
        ["a", "b", "c"],
        [_make_meta("p1", 0, ["proj"]), _make_meta("p1", 1, ["proj"]), _make_meta("p2", 0, ["proj"])],
    )
    papers = store.list_papers()
    assert len(papers) == 2
    p1 = next(p for p in papers if p["paper_id"] == "p1")
    assert p1["chunk_count"] == 2


def test_search_multi_project_paper(tmp_path, shared_embedder):
    """A paper shared across projects X and Y should appear in searches for either."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(
        ["multi-project paper about FLIM", "core paper about imaging"],
        [
            _make_meta("p1", 0, ["project-x", "project-y"]),
            _make_meta("p2", 0),  # core
        ],
    )
    results_x = store.search("FLIM imaging", top_k=5, project="project-x")
    results_y = store.search("FLIM imaging", top_k=5, project="project-y")
    ids_x = {r.metadata["paper_id"] for r in results_x}
    ids_y = {r.metadata["paper_id"] for r in results_y}
    assert "p1" in ids_x, "multi-project paper should appear in project-x"
    assert "p1" in ids_y, "multi-project paper should appear in project-y"
    assert "p2" in ids_x, "core paper should appear in project-x"
    assert "p2" in ids_y, "core paper should appear in project-y"


def test_add_project_to_paper(tmp_path, shared_embedder):
    """add_project_to_paper should update chunk metadata without re-ingestion."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(
        ["chunk about FLIM"],
        [_make_meta("p1", 0, ["project-y"])],
    )
    updated = store.add_project_to_paper("p1", "project-x")
    assert updated == 1
    # Verify paper is now in both projects
    results = store.search("FLIM", top_k=5, project="project-x")
    assert any(r.metadata["paper_id"] == "p1" for r in results)
    results = store.search("FLIM", top_k=5, project="project-y")
    assert any(r.metadata["paper_id"] == "p1" for r in results)


def test_move_paper_to_core(tmp_path, shared_embedder):
    """move_paper_to_core should replace project associations with core marker."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(
        ["chunk about FLIM"],
        [_make_meta("p1", 0, ["project-y"])],
    )
    updated = store.move_paper_to_core("p1")
    assert updated == 1
    # Paper should now be visible in core-only search
    results = store.search("FLIM", top_k=5, core_only=True)
    assert any(r.metadata["paper_id"] == "p1" for r in results)
    # And no longer in project-y-only results (since it's now core)
    results_proj = store.search("FLIM", top_k=5, project="project-y")
    ids = {r.metadata["paper_id"] for r in results_proj}
    assert "p1" in ids, "core papers are visible from project scope"


def test_remove_project_from_paper(tmp_path, shared_embedder):
    """remove_project_from_paper should remove one project but keep others."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(
        ["chunk about FLIM"],
        [_make_meta("p1", 0, ["project-x", "project-y"])],
    )
    updated = store.remove_project_from_paper("p1", "project-x")
    assert updated == 1
    # Paper should still be visible in project-y
    results = store.search("FLIM", top_k=5, project="project-y")
    assert any(r.metadata["paper_id"] == "p1" for r in results)
    # Paper should NOT be visible in project-x-only search
    results_x = store.search("FLIM", top_k=5, project="project-x")
    ids_x = {r.metadata["paper_id"] for r in results_x}
    assert "p1" not in ids_x


def test_remove_project_from_paper_nonexistent(tmp_path, shared_embedder):
    """Removing a project that paper doesn't belong to should be a no-op."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(
        ["chunk about FLIM"],
        [_make_meta("p1", 0, ["project-x"])],
    )
    updated = store.remove_project_from_paper("p1", "project-z")
    assert updated == 0


def test_find_paper_by_doi_returns_projects(tmp_path, shared_embedder):
    """find_paper_by_doi should include the projects list."""
    store = DocumentStore(chroma_dir=tmp_path / "chroma", embedder=shared_embedder)
    store.add_chunks(
        ["chunk about FLIM"],
        [_make_meta("p1", 0, ["project-x"])],
    )
    # Need to set paper_doi on the metadata
    meta = _make_meta("p2", 0)
    meta.paper_doi = "10.1234/test"
    store.add_chunks(["another chunk"], [meta])
    result = store.find_paper_by_doi("10.1234/test")
    assert result is not None
    assert "projects" in result
    assert CORE_MARKER in result["projects"]
