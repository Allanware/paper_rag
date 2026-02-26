from backend.config import Settings


def test_core_papers_path():
    s = Settings(data_dir="/tmp/test-data")
    assert str(s.core_papers_path) == "/tmp/test-data/core_papers.json"


def test_projects_dir():
    s = Settings(data_dir="/tmp/test-data")
    assert str(s.projects_dir) == "/tmp/test-data/projects"
