from backend.management.projects import ProjectManager


def test_create_and_list(tmp_path):
    pm = ProjectManager(tmp_path / "projects.json")
    pm.create("flim-review", "Review of FLIM methods")
    projects = pm.list_all()
    assert len(projects) == 1
    assert projects[0]["name"] == "flim-review"


def test_create_duplicate_raises(tmp_path):
    pm = ProjectManager(tmp_path / "projects.json")
    pm.create("proj")
    import pytest
    with pytest.raises(ValueError, match="already exists"):
        pm.create("proj")


def test_delete(tmp_path):
    pm = ProjectManager(tmp_path / "projects.json")
    pm.create("proj")
    pm.delete("proj")
    assert len(pm.list_all()) == 0


def test_persistence(tmp_path):
    path = tmp_path / "projects.json"
    pm1 = ProjectManager(path)
    pm1.create("proj")
    pm2 = ProjectManager(path)
    assert len(pm2.list_all()) == 1
