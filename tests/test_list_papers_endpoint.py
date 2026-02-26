from backend.ingestion.catalog import PaperCatalog
from backend.ingestion.ingestion_log import IngestionLog
from backend.management.projects import ProjectManager
from backend.models import IngestionRecord


def _setup(tmp_path):
    """Set up catalog, log, and project manager with test data."""
    catalog = PaperCatalog(tmp_path / "core_papers.json")
    catalog.append({
        "doi": "10.1/core",
        "title": "Core Paper",
        "year": 2020,
        "journal": "J1",
        "authors": ["Smith A", "Doe B"],
        "source": "skala",
        "author_position": "first",
        "pmid": "123",
    })
    catalog.append({
        "doi": "10.1/not-ingested",
        "title": "Not Ingested",
        "year": 2021,
        "journal": "J2",
        "authors": ["Jones C"],
        "source": "skala",
        "author_position": "last",
        "pmid": "",
    })

    log = IngestionLog(tmp_path / "log.json")
    log.record(IngestionRecord(
        doi="10.1/core", paper_id="p1", status="success",
        chunk_count=10, title="Core Paper", filename="core.pdf",
    ))
    log.record(IngestionRecord(
        doi="10.1/not-ingested", paper_id="p2", status="failed",
        chunk_count=0, title="Not Ingested", filename="ni.pdf",
        error="parse error",
    ))

    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj1")
    pm.add_paper("proj1", "10.1/proj-paper")

    # Also add the project paper to catalog + log
    catalog.append({
        "doi": "10.1/proj-paper",
        "title": "Project Paper",
        "year": 2023,
        "journal": "J3",
        "authors": ["Lee D"],
        "source": "manual",
        "author_position": "n/a",
        "pmid": "",
    })
    log.record(IngestionRecord(
        doi="10.1/proj-paper", paper_id="p3", status="success",
        chunk_count=5, title="Project Paper", filename="proj.pdf",
    ))

    return catalog, log, pm


def test_list_all_papers_returns_only_ingested(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    papers = _build_paper_list(catalog, log, pm, project=None)
    assert len(papers) == 2
    dois = {p["paper_doi"] for p in papers}
    assert "10.1/core" in dois
    assert "10.1/proj-paper" in dois
    assert "10.1/not-ingested" not in dois


def test_list_papers_with_project_includes_core_and_project(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    papers = _build_paper_list(catalog, log, pm, project="proj1")
    dois = {p["paper_doi"] for p in papers}
    assert "10.1/core" in dois
    assert "10.1/proj-paper" in dois


def test_list_papers_enriches_with_chunk_count(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    papers = _build_paper_list(catalog, log, pm, project=None)
    core = next(p for p in papers if p["paper_doi"] == "10.1/core")
    assert core["chunk_count"] == 10


def test_paper_has_expected_fields(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    papers = _build_paper_list(catalog, log, pm, project=None)
    paper = papers[0]
    for field in ["paper_id", "paper_title", "paper_authors", "paper_year",
                  "paper_doi", "paper_journal", "chunk_count", "created_at", "source"]:
        assert field in paper, f"Missing field: {field}"
