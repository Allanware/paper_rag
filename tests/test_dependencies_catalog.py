from backend.ingestion import dependencies


# The autouse isolate_tests fixture (tests/conftest.py) points settings at a temp data dir
# and resets the singletons. Patching settings with a MagicMock here made MetadataDB create
# "<MagicMock ...>" SQLite files in the repo root.
def test_get_catalog_returns_paper_catalog():
    catalog = dependencies.get_catalog()
    assert catalog is not None
    assert catalog.list_all() == []


def test_get_project_manager_returns_manager():
    pm = dependencies.get_project_manager()
    assert pm is not None
