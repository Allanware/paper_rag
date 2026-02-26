from backend.ingestion.router import _build_project_paper


def test_build_project_paper_from_result():
    result = {
        "doi": "10.1/test",
        "title": "Test Paper",
        "authors": ["Smith, John", "Doe, Jane"],
        "year": 2024,
        "journal": "Test Journal",
        "chunks": 10,
    }
    entry = _build_project_paper(result)
    assert entry is not None
    assert entry["source"] == "manual"
    assert entry["doi"] == "10.1/test"
    assert entry["title"] == "Test Paper"


def test_build_project_paper_skips_duplicates():
    result = {"doi": "10.1/dup", "title": "T", "authors": [], "year": 2024, "journal": "", "chunks": 5, "duplicate": True}
    assert _build_project_paper(result) is None


def test_build_project_paper_skips_zero_chunks():
    result = {"doi": "10.1/empty", "title": "T", "authors": [], "year": 2024, "journal": "", "chunks": 0}
    assert _build_project_paper(result) is None


def test_build_project_paper_skips_no_doi():
    result = {"doi": None, "title": "T", "authors": [], "year": 2024, "journal": "", "chunks": 5}
    assert _build_project_paper(result) is None
