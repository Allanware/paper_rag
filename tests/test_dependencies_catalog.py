from unittest.mock import patch
from backend.ingestion import dependencies


def test_get_catalog_returns_paper_catalog(tmp_path):
    with patch("backend.config.settings") as mock_settings:
        mock_settings.core_papers_path = tmp_path / "core_papers.json"
        dependencies._catalog = None
        catalog = dependencies.get_catalog()
        assert catalog is not None
        assert catalog.list_all() == []


def test_get_project_manager_returns_manager(tmp_path):
    with patch("backend.config.settings") as mock_settings:
        mock_settings.projects_dir = tmp_path / "projects"
        dependencies._project_manager = None
        pm = dependencies.get_project_manager()
        assert pm is not None
