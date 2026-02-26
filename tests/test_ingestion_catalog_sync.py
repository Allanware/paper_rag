from backend.ingestion.catalog import PaperCatalog


def test_append_to_catalog_adds_manual_paper(tmp_path):
    from backend.ingestion.router import _append_to_catalog
    catalog = PaperCatalog(tmp_path / "core_papers.json")

    result = {
        "doi": "10.1/test",
        "title": "Test Paper",
        "authors": ["Smith, John", "Doe, Jane"],
        "year": 2024,
        "journal": "Test Journal",
        "chunks": 10,
    }

    _append_to_catalog(catalog, result)
    papers = catalog.list_all()
    assert len(papers) == 1
    assert papers[0]["source"] == "manual"
    assert papers[0]["doi"] == "10.1/test"


def test_append_to_catalog_skips_duplicates(tmp_path):
    from backend.ingestion.router import _append_to_catalog
    catalog = PaperCatalog(tmp_path / "core_papers.json")

    result = {"doi": "10.1/dup", "title": "T", "authors": [], "year": 2024, "journal": "", "chunks": 5}
    _append_to_catalog(catalog, result)
    _append_to_catalog(catalog, result)
    assert len(catalog.list_all()) == 1


def test_append_to_catalog_skips_zero_chunks(tmp_path):
    from backend.ingestion.router import _append_to_catalog
    catalog = PaperCatalog(tmp_path / "core_papers.json")

    result = {"doi": "10.1/empty", "title": "T", "authors": [], "year": 2024, "journal": "", "chunks": 0}
    _append_to_catalog(catalog, result)
    assert len(catalog.list_all()) == 0


def test_append_to_catalog_skips_no_doi(tmp_path):
    from backend.ingestion.router import _append_to_catalog
    catalog = PaperCatalog(tmp_path / "core_papers.json")

    result = {"doi": None, "title": "T", "authors": [], "year": 2024, "journal": "", "chunks": 5}
    _append_to_catalog(catalog, result)
    assert len(catalog.list_all()) == 0
