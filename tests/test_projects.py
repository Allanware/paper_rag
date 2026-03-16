import json
import pytest
from backend.management.projects import ProjectManager
from backend.metadata_db import MetadataDB


def _make_pm(tmp_path, name="test.db"):
    return ProjectManager(tmp_path / "projects", MetadataDB(tmp_path / name))


def test_create_and_list(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("flim-review", "Review of FLIM methods")
    projects = pm.list_all()
    assert len(projects) == 1
    assert projects[0]["name"] == "flim-review"


def test_create_writes_config(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    config_path = tmp_path / "projects" / "proj" / "config.json"
    assert config_path.exists()


def test_create_duplicate_raises(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    with pytest.raises(ValueError, match="already exists"):
        pm.create("proj")


def test_delete_directory(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    pm.delete_directory("proj")
    assert len(pm.list_all()) == 0
    assert not (tmp_path / "projects" / "proj").exists()


def test_get(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj", "desc")
    result = pm.get("proj")
    assert result is not None
    assert result["name"] == "proj"
    assert result["description"] == "desc"
    assert pm.get("nonexistent") is None


def test_add_paper(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    pm.add_paper("proj", {"doi": "10.1234/test", "title": "Test"})
    dois = pm.get_paper_dois("proj")
    assert dois == ["10.1234/test"]


def test_add_paper_deduplicates(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    pm.add_paper("proj", {"doi": "10.1234/test", "title": "Test"})
    pm.add_paper("proj", {"doi": "10.1234/test", "title": "Test"})
    assert len(pm.get_paper_dois("proj")) == 1


def test_remove_paper(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    pm.add_paper("proj", {"doi": "10.1234/test", "title": "Test"})
    pm.remove_paper("proj", "10.1234/test")
    assert pm.get_paper_dois("proj") == []


def test_get_paper_dois_empty(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    assert pm.get_paper_dois("proj") == []


def test_get_papers_returns_full_entries(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    entry = {"doi": "10.1/a", "title": "Paper A", "year": 2024, "journal": "J1", "authors": ["Smith A"]}
    pm.add_paper("proj", entry)
    papers = pm.get_papers("proj")
    assert len(papers) == 1
    assert papers[0]["title"] == "Paper A"
    assert papers[0]["doi"] == "10.1/a"


def test_persistence(tmp_path):
    db_path = tmp_path / "persist.db"
    projects_dir = tmp_path / "projects"
    pm1 = ProjectManager(projects_dir, MetadataDB(db_path))
    pm1.create("proj")
    pm1.add_paper("proj", {"doi": "10.1/a", "title": "A"})
    pm2 = ProjectManager(projects_dir, MetadataDB(db_path))
    assert len(pm2.list_all()) == 1
    assert pm2.get_paper_dois("proj") == ["10.1/a"]


def test_remove_paper_from_all(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj1")
    pm.create("proj2")
    pm.add_paper("proj1", {"doi": "10.1/x", "title": "X"})
    pm.add_paper("proj2", {"doi": "10.1/x", "title": "X"})
    pm.remove_paper_from_all("10.1/x")
    assert pm.get_paper_dois("proj1") == []
    assert pm.get_paper_dois("proj2") == []


def test_delete_papers_metadata_cleans_up_papers(tmp_path):
    pm = _make_pm(tmp_path)
    pm.create("proj")
    pm.add_paper("proj", {"doi": "10.1/a", "title": "A"})
    pm.add_paper("proj", {"doi": "10.1/b", "title": "B"})
    pm.delete_papers_metadata("proj")
    pm.delete_directory("proj")
    # Re-create the project — papers should be gone from SQLite
    pm.create("proj")
    assert pm.get_paper_dois("proj") == []
