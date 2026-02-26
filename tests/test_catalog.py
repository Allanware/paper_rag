import json
import pytest
from backend.ingestion.catalog import PaperCatalog


def test_load_empty(tmp_path):
    catalog = PaperCatalog(tmp_path / "core_papers.json")
    assert catalog.list_all() == []


def test_append_and_list(tmp_path):
    catalog = PaperCatalog(tmp_path / "core_papers.json")
    catalog.append({
        "doi": "10.1234/test",
        "title": "Test Paper",
        "year": 2024,
        "journal": "Test Journal",
        "authors": ["Smith A"],
        "source": "manual",
        "author_position": "n/a",
        "pmid": "",
    })
    papers = catalog.list_all()
    assert len(papers) == 1
    assert papers[0]["doi"] == "10.1234/test"


def test_append_deduplicates_by_doi(tmp_path):
    catalog = PaperCatalog(tmp_path / "core_papers.json")
    entry = {
        "doi": "10.1234/dup",
        "title": "Paper",
        "year": 2024,
        "journal": "",
        "authors": [],
        "source": "manual",
        "author_position": "n/a",
        "pmid": "",
    }
    catalog.append(entry)
    catalog.append(entry)
    assert len(catalog.list_all()) == 1


def test_get_by_doi(tmp_path):
    catalog = PaperCatalog(tmp_path / "core_papers.json")
    catalog.append({
        "doi": "10.1234/find",
        "title": "Find Me",
        "year": 2024,
        "journal": "",
        "authors": [],
        "source": "skala",
        "author_position": "first",
        "pmid": "",
    })
    result = catalog.get_by_doi("10.1234/find")
    assert result is not None
    assert result["title"] == "Find Me"
    assert catalog.get_by_doi("10.9999/nope") is None


def test_merge_papers(tmp_path):
    catalog = PaperCatalog(tmp_path / "core_papers.json")
    existing = [
        {"doi": "10.1/a", "title": "A", "year": 2020, "journal": "", "authors": [],
         "source": "skala", "author_position": "first", "pmid": ""},
    ]
    new_papers = [
        {"doi": "10.1/a", "title": "A dup", "year": 2020, "journal": "", "authors": [],
         "source": "skala", "author_position": "first", "pmid": ""},
        {"doi": "10.1/b", "title": "B", "year": 2021, "journal": "", "authors": [],
         "source": "backbone", "author_position": "n/a", "pmid": ""},
    ]
    for p in existing:
        catalog.append(p)
    added = catalog.merge(new_papers)
    assert added == 1
    assert len(catalog.list_all()) == 2


def test_persistence(tmp_path):
    path = tmp_path / "core_papers.json"
    cat1 = PaperCatalog(path)
    cat1.append({
        "doi": "10.1/persist",
        "title": "Persist",
        "year": 2024,
        "journal": "",
        "authors": [],
        "source": "manual",
        "author_position": "n/a",
        "pmid": "",
    })
    cat2 = PaperCatalog(path)
    assert len(cat2.list_all()) == 1


def test_corrupt_file(tmp_path):
    path = tmp_path / "core_papers.json"
    path.write_text("not valid json{{{")
    catalog = PaperCatalog(path)
    assert catalog.list_all() == []
