from unittest.mock import patch

from backend.ingestion.catalog import PaperCatalog
from backend.ingestion.ingestion_log import IngestionLog
from backend.management.projects import ProjectManager
from backend.metadata_db import MetadataDB
from backend.models import IngestionRecord


def _setup(tmp_path):
    """Set up catalog, log, and project manager with test data."""
    db = MetadataDB(tmp_path / "test.db")
    catalog = PaperCatalog(db)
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

    log = IngestionLog(db)
    log.record(IngestionRecord(
        doi="10.1/core", paper_id="p1", status="success",
        chunk_count=10, title="Core Paper", filename="core.pdf",
    ))
    log.record(IngestionRecord(
        doi="10.1/not-ingested", paper_id="p2", status="failed",
        chunk_count=0, title="Not Ingested", filename="ni.pdf",
        error="parse error",
    ))

    pm = ProjectManager(tmp_path / "projects", db)
    pm.create("proj1")

    # Project-specific paper (NOT in catalog)
    pm.add_paper("proj1", {
        "doi": "10.1/proj-paper",
        "title": "Project Paper",
        "year": 2023,
        "journal": "J3",
        "authors": ["Lee D"],
        "source": "manual",
    })
    log.record(IngestionRecord(
        doi="10.1/proj-paper", paper_id="p3", status="success",
        chunk_count=5, title="Project Paper", filename="proj.pdf",
    ))

    return catalog, log, pm


def test_list_all_papers_returns_core_and_all_project(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    with patch("backend.management.router.get_catalog", return_value=catalog), \
         patch("backend.management.router.get_ingestion_log", return_value=log), \
         patch("backend.management.router.get_project_manager", return_value=pm):
        papers = _build_paper_list()
    # "All" includes core + all project papers (but only if ingested)
    assert len(papers) == 2
    dois = {p["paper_doi"] for p in papers}
    assert "10.1/core" in dois
    assert "10.1/proj-paper" in dois
    assert "10.1/not-ingested" not in dois


def test_list_core_only(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    with patch("backend.management.router.get_catalog", return_value=catalog), \
         patch("backend.management.router.get_ingestion_log", return_value=log), \
         patch("backend.management.router.get_project_manager", return_value=pm):
        papers = _build_paper_list(scope="core")
    # scope=core returns only core catalog papers
    assert len(papers) == 1
    assert papers[0]["paper_doi"] == "10.1/core"


def test_list_papers_with_project_includes_core_and_project(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    with patch("backend.management.router.get_catalog", return_value=catalog), \
         patch("backend.management.router.get_ingestion_log", return_value=log), \
         patch("backend.management.router.get_project_manager", return_value=pm):
        papers = _build_paper_list(project="proj1")
    dois = {p["paper_doi"] for p in papers}
    assert "10.1/core" in dois
    assert "10.1/proj-paper" in dois


def test_list_papers_enriches_with_chunk_count(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    with patch("backend.management.router.get_catalog", return_value=catalog), \
         patch("backend.management.router.get_ingestion_log", return_value=log), \
         patch("backend.management.router.get_project_manager", return_value=pm):
        papers = _build_paper_list(project=None)
    core = next(p for p in papers if p["paper_doi"] == "10.1/core")
    assert core["chunk_count"] == 10


def test_paper_has_expected_fields(tmp_path):
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    with patch("backend.management.router.get_catalog", return_value=catalog), \
         patch("backend.management.router.get_ingestion_log", return_value=log), \
         patch("backend.management.router.get_project_manager", return_value=pm):
        papers = _build_paper_list(project=None)
    paper = papers[0]
    for field in ["paper_id", "paper_title", "paper_authors", "paper_year",
                  "paper_doi", "paper_journal", "chunk_count", "created_at", "source", "group"]:
        assert field in paper, f"Missing field: {field}"


def test_project_paper_metadata_from_project_not_catalog(tmp_path):
    """Project-specific papers get metadata from project papers.json, not catalog."""
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    with patch("backend.management.router.get_catalog", return_value=catalog), \
         patch("backend.management.router.get_ingestion_log", return_value=log), \
         patch("backend.management.router.get_project_manager", return_value=pm):
        papers = _build_paper_list(project="proj1")
    proj_paper = next(p for p in papers if p["paper_doi"] == "10.1/proj-paper")
    assert proj_paper["paper_title"] == "Project Paper"
    assert proj_paper["paper_journal"] == "J3"
    assert proj_paper["source"] == "manual"


def test_group_field_assignment(tmp_path):
    """Core papers get group 'Core Library', project papers get project name."""
    from backend.management.router import _build_paper_list
    catalog, log, pm = _setup(tmp_path)
    with patch("backend.management.router.get_catalog", return_value=catalog), \
         patch("backend.management.router.get_ingestion_log", return_value=log), \
         patch("backend.management.router.get_project_manager", return_value=pm):
        papers = _build_paper_list(project="proj1")
    core = next(p for p in papers if p["paper_doi"] == "10.1/core")
    proj = next(p for p in papers if p["paper_doi"] == "10.1/proj-paper")
    assert core["group"] == "Core Library"
    assert proj["group"] == "proj1"
