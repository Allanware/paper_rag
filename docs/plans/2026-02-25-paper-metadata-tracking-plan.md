# Paper Metadata Tracking Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Unify paper metadata tracking into a layered catalog: `core_papers.json` (all known papers), `ingestion_log.json` (ingestion state), and per-project directories with `papers.json` (project-specific uploads).

**Architecture:** Three JSON-based data layers replace the current fragmented files. `core_papers.json` merges skala + backbone + manual papers. `ProjectManager` moves from single `projects.json` to per-project directories under `data/projects/`. The frontend library endpoint reads from these files instead of scanning ChromaDB chunks.

**Tech Stack:** Python 3.12+, FastAPI, JSON file storage, React/TypeScript frontend

---

### Task 1: Add `core_papers_path` and `projects_dir` to Settings

**Files:**
- Modify: `backend/config.py:38-40`
- Test: `tests/test_config_paths.py` (create)

**Step 1: Write the failing test**

Create `tests/test_config_paths.py`:

```python
from backend.config import Settings


def test_core_papers_path():
    s = Settings(data_dir="/tmp/test-data")
    assert str(s.core_papers_path) == "/tmp/test-data/core_papers.json"


def test_projects_dir():
    s = Settings(data_dir="/tmp/test-data")
    assert str(s.projects_dir) == "/tmp/test-data/projects"


def test_projects_path_still_exists():
    """Ensure we don't break existing projects_path during migration."""
    s = Settings(data_dir="/tmp/test-data")
    assert str(s.projects_path) == "/tmp/test-data/projects.json"
```

**Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_config_paths.py -v`
Expected: FAIL — `Settings` has no `core_papers_path` or `projects_dir` attribute

**Step 3: Write minimal implementation**

In `backend/config.py`, add two new properties after line 40 (`projects_path`):

```python
    @property
    def core_papers_path(self) -> Path:
        return self.data_dir / "core_papers.json"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"
```

Keep `projects_path` for now (backward compatibility during migration).

**Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_config_paths.py -v`
Expected: 3 PASS

**Step 5: Commit**

```bash
git add backend/config.py tests/test_config_paths.py
git commit -m "feat: add core_papers_path and projects_dir to Settings"
```

---

### Task 2: Create `PaperCatalog` class for `core_papers.json`

**Files:**
- Create: `backend/ingestion/catalog.py`
- Test: `tests/test_catalog.py` (create)

**Step 1: Write the failing tests**

Create `tests/test_catalog.py`:

```python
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
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_catalog.py -v`
Expected: FAIL — module `backend.ingestion.catalog` does not exist

**Step 3: Write implementation**

Create `backend/ingestion/catalog.py`:

```python
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class PaperCatalog:
    """JSON-backed catalog of all known papers, keyed by DOI."""

    def __init__(self, path: Path):
        self._path = path
        self._papers: list[dict] = []
        self._doi_index: set[str] = set()
        if path.exists():
            try:
                self._papers = json.loads(path.read_text())
                self._doi_index = {
                    p["doi"].lower().strip()
                    for p in self._papers
                    if p.get("doi")
                }
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load paper catalog from %s: %s", path, e)

    def list_all(self) -> list[dict]:
        return list(self._papers)

    def get_by_doi(self, doi: str) -> dict | None:
        doi_lower = doi.lower().strip()
        for p in self._papers:
            if p.get("doi", "").lower().strip() == doi_lower:
                return p
        return None

    def append(self, entry: dict) -> bool:
        """Append a paper entry. Returns False if DOI already exists."""
        doi = entry.get("doi", "")
        if doi:
            doi_lower = doi.lower().strip()
            if doi_lower in self._doi_index:
                return False
            self._doi_index.add(doi_lower)
        self._papers.append(entry)
        self._save()
        return True

    def merge(self, new_papers: list[dict]) -> int:
        """Merge new papers, deduplicating by DOI. Returns count of added papers."""
        added = 0
        for p in new_papers:
            if self.append(p):
                added += 1
        return added

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._papers, indent=2, ensure_ascii=False))
```

**Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_catalog.py -v`
Expected: All PASS

**Step 5: Commit**

```bash
git add backend/ingestion/catalog.py tests/test_catalog.py
git commit -m "feat: add PaperCatalog class for unified core_papers.json"
```

---

### Task 3: Refactor `ProjectManager` to per-project directories

**Files:**
- Modify: `backend/management/projects.py:1-44`
- Modify: `tests/test_projects.py:1-33`

**Step 1: Write the failing tests**

Replace `tests/test_projects.py` with:

```python
import json
import pytest
from backend.management.projects import ProjectManager


def test_create_and_list(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("flim-review", "Review of FLIM methods")
    projects = pm.list_all()
    assert len(projects) == 1
    assert projects[0]["name"] == "flim-review"


def test_create_writes_config_and_papers(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj")
    config_path = tmp_path / "projects" / "proj" / "config.json"
    papers_path = tmp_path / "projects" / "proj" / "papers.json"
    assert config_path.exists()
    assert papers_path.exists()
    assert json.loads(papers_path.read_text()) == []


def test_create_duplicate_raises(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj")
    with pytest.raises(ValueError, match="already exists"):
        pm.create("proj")


def test_delete(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj")
    pm.delete("proj")
    assert len(pm.list_all()) == 0
    assert not (tmp_path / "projects" / "proj").exists()


def test_get(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj", "desc")
    result = pm.get("proj")
    assert result is not None
    assert result["name"] == "proj"
    assert result["description"] == "desc"
    assert pm.get("nonexistent") is None


def test_add_paper(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj")
    pm.add_paper("proj", "10.1234/test")
    dois = pm.get_paper_dois("proj")
    assert dois == ["10.1234/test"]


def test_add_paper_deduplicates(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj")
    pm.add_paper("proj", "10.1234/test")
    pm.add_paper("proj", "10.1234/test")
    assert len(pm.get_paper_dois("proj")) == 1


def test_remove_paper(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj")
    pm.add_paper("proj", "10.1234/test")
    pm.remove_paper("proj", "10.1234/test")
    assert pm.get_paper_dois("proj") == []


def test_get_paper_dois_empty(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj")
    assert pm.get_paper_dois("proj") == []


def test_persistence(tmp_path):
    projects_dir = tmp_path / "projects"
    pm1 = ProjectManager(projects_dir)
    pm1.create("proj")
    pm1.add_paper("proj", "10.1/a")
    pm2 = ProjectManager(projects_dir)
    assert len(pm2.list_all()) == 1
    assert pm2.get_paper_dois("proj") == ["10.1/a"]


def test_remove_paper_from_all_projects(tmp_path):
    pm = ProjectManager(tmp_path / "projects")
    pm.create("proj1")
    pm.create("proj2")
    pm.add_paper("proj1", "10.1/x")
    pm.add_paper("proj2", "10.1/x")
    pm.remove_paper_from_all("10.1/x")
    assert pm.get_paper_dois("proj1") == []
    assert pm.get_paper_dois("proj2") == []
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_projects.py -v`
Expected: FAIL — `ProjectManager(tmp_path / "projects")` doesn't match old constructor signature

**Step 3: Write implementation**

Replace `backend/management/projects.py`:

```python
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path


class ProjectManager:
    def __init__(self, projects_dir: Path):
        self._dir = projects_dir

    def create(self, name: str, description: str = "") -> dict:
        project_dir = self._dir / name
        if project_dir.exists():
            raise ValueError(f"Project '{name}' already exists")
        project_dir.mkdir(parents=True, exist_ok=True)
        config = {
            "name": name,
            "description": description,
            "created_date": datetime.now(timezone.utc).isoformat(),
        }
        (project_dir / "config.json").write_text(json.dumps(config, indent=2))
        (project_dir / "papers.json").write_text("[]")
        return config

    def list_all(self) -> list[dict]:
        if not self._dir.exists():
            return []
        projects = []
        for config_path in sorted(self._dir.glob("*/config.json")):
            try:
                projects.append(json.loads(config_path.read_text()))
            except (json.JSONDecodeError, OSError):
                continue
        return projects

    def get(self, name: str) -> dict | None:
        config_path = self._dir / name / "config.json"
        if not config_path.exists():
            return None
        try:
            return json.loads(config_path.read_text())
        except (json.JSONDecodeError, OSError):
            return None

    def delete(self, name: str) -> bool:
        project_dir = self._dir / name
        if project_dir.exists():
            shutil.rmtree(project_dir)
            return True
        return False

    def add_paper(self, project: str, doi: str) -> None:
        papers_path = self._dir / project / "papers.json"
        dois = self._load_papers(papers_path)
        if doi not in dois:
            dois.append(doi)
            self._save_papers(papers_path, dois)

    def remove_paper(self, project: str, doi: str) -> None:
        papers_path = self._dir / project / "papers.json"
        dois = self._load_papers(papers_path)
        if doi in dois:
            dois.remove(doi)
            self._save_papers(papers_path, dois)

    def remove_paper_from_all(self, doi: str) -> None:
        if not self._dir.exists():
            return
        for papers_path in self._dir.glob("*/papers.json"):
            dois = self._load_papers(papers_path)
            if doi in dois:
                dois.remove(doi)
                self._save_papers(papers_path, dois)

    def get_paper_dois(self, project: str) -> list[str]:
        papers_path = self._dir / project / "papers.json"
        return self._load_papers(papers_path)

    def _load_papers(self, path: Path) -> list[str]:
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return []

    def _save_papers(self, path: Path, dois: list[str]) -> None:
        path.write_text(json.dumps(dois, indent=2))
```

**Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_projects.py -v`
Expected: All PASS

**Step 5: Commit**

```bash
git add backend/management/projects.py tests/test_projects.py
git commit -m "refactor: ProjectManager to per-project directories"
```

---

### Task 4: Add `get_catalog()` and `get_project_manager()` to dependencies

**Files:**
- Modify: `backend/ingestion/dependencies.py:1-78`
- Modify: `backend/config.py` (keep `projects_path` for now)

**Step 1: Write the failing test**

Add to a new `tests/test_dependencies_catalog.py`:

```python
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
```

**Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_dependencies_catalog.py -v`
Expected: FAIL — `dependencies` has no `get_catalog` or `_catalog`

**Step 3: Write implementation**

In `backend/ingestion/dependencies.py`, add imports and singletons:

After the existing imports (line 8), add:

```python
from backend.ingestion.catalog import PaperCatalog
from backend.management.projects import ProjectManager
```

After `_ingestion_log` (line 17), add:

```python
_catalog: PaperCatalog | None = None
_project_manager: ProjectManager | None = None
```

After `get_ingestion_log()` (line 67), add:

```python
def get_catalog() -> PaperCatalog:
    global _catalog
    if _catalog is None:
        _catalog = PaperCatalog(backend.config.settings.core_papers_path)
    return _catalog


def get_project_manager() -> ProjectManager:
    global _project_manager
    if _project_manager is None:
        _project_manager = ProjectManager(backend.config.settings.projects_dir)
    return _project_manager
```

In the `reset()` function, add:

```python
    _catalog = None
    _project_manager = None
```

And add `_catalog` and `_project_manager` to the global statement in `reset()`.

**Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_dependencies_catalog.py -v`
Expected: All PASS

**Step 5: Commit**

```bash
git add backend/ingestion/dependencies.py tests/test_dependencies_catalog.py
git commit -m "feat: add get_catalog() and get_project_manager() singletons"
```

---

### Task 5: Rewrite `GET /papers` to read from catalog + ingestion log

**Files:**
- Modify: `backend/management/router.py:36-42`
- Test: `tests/test_list_papers_endpoint.py` (create)

**Step 1: Write the failing tests**

Create `tests/test_list_papers_endpoint.py`:

```python
import json
from unittest.mock import patch, MagicMock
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
    # Only "Core Paper" and "Project Paper" are ingested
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
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_list_papers_endpoint.py -v`
Expected: FAIL — `_build_paper_list` does not exist in `management.router`

**Step 3: Write implementation**

Rewrite `backend/management/router.py`:

```python
from fastapi import APIRouter
from pydantic import BaseModel

from backend.ingestion.catalog import PaperCatalog
from backend.ingestion.dependencies import get_catalog, get_ingestion_log, get_project_manager, get_store
from backend.ingestion.ingestion_log import IngestionLog
from backend.management.projects import ProjectManager

router = APIRouter(tags=["management"])


class CreateProjectRequest(BaseModel):
    name: str
    description: str = ""


def _build_paper_list(
    catalog: PaperCatalog,
    log: IngestionLog,
    pm: ProjectManager,
    project: str | None = None,
) -> list[dict]:
    """Build the paper list for the library endpoint.

    Returns only successfully ingested papers, enriched with metadata
    from the catalog and chunk counts from the ingestion log.
    """
    # Collect all DOIs that are in scope
    catalog_papers = catalog.list_all()

    if project:
        # Core papers + project-specific papers
        project_dois = set(pm.get_paper_dois(project))
        # All catalog papers are in scope (core), plus project-specific ones
        candidate_dois = {p["doi"] for p in catalog_papers if p.get("doi")}
        candidate_dois |= project_dois
    else:
        candidate_dois = {p["doi"] for p in catalog_papers if p.get("doi")}

    # Filter to only successfully ingested papers
    all_records = log.all_records()
    ingested = {
        r["doi"]: r for r in all_records
        if r.get("doi") and r["status"] == "success" and r["doi"] in candidate_dois
    }

    # Build enriched paper list
    # Index catalog by DOI for fast lookup
    catalog_by_doi = {}
    for p in catalog_papers:
        doi = p.get("doi", "")
        if doi:
            catalog_by_doi[doi.lower().strip()] = p

    result = []
    for doi, record in ingested.items():
        catalog_entry = catalog_by_doi.get(doi.lower().strip(), {})
        authors_raw = catalog_entry.get("authors", [])
        if isinstance(authors_raw, list):
            # Build citation key style: "Smith et al., 2024"
            if len(authors_raw) == 0:
                authors_str = "Unknown"
            elif len(authors_raw) == 1:
                authors_str = authors_raw[0]
            elif len(authors_raw) == 2:
                last1 = authors_raw[0].split(",")[0].split()[-1] if authors_raw[0] else ""
                last2 = authors_raw[1].split(",")[0].split()[-1] if authors_raw[1] else ""
                authors_str = f"{last1} & {last2}"
            else:
                last1 = authors_raw[0].split(",")[0].split()[-1] if authors_raw[0] else ""
                authors_str = f"{last1} et al."
        else:
            authors_str = str(authors_raw)

        result.append({
            "paper_id": record.get("paper_id", ""),
            "paper_title": catalog_entry.get("title") or record.get("title", ""),
            "paper_authors": authors_str,
            "paper_year": catalog_entry.get("year") or record.get("year", 0),
            "paper_doi": doi,
            "paper_journal": catalog_entry.get("journal", ""),
            "chunk_count": record.get("chunk_count", 0),
            "created_at": record.get("timestamp", ""),
            "source": catalog_entry.get("source", "unknown"),
        })

    return result


@router.get("/projects")
async def list_projects():
    return get_project_manager().list_all()


@router.post("/projects")
async def create_project(req: CreateProjectRequest):
    return get_project_manager().create(req.name, req.description)


@router.delete("/projects/{name}")
async def delete_project(name: str):
    deleted = get_project_manager().delete(name)
    return {"deleted": deleted}


@router.get("/papers")
async def list_papers(project: str | None = None):
    catalog = get_catalog()
    log = get_ingestion_log()
    pm = get_project_manager()
    return _build_paper_list(catalog, log, pm, project=project)


@router.delete("/papers/{paper_id}")
async def delete_paper(paper_id: str):
    store = get_store()
    log = get_ingestion_log()
    pm = get_project_manager()

    # Find DOI before deleting from store
    papers = store.list_papers()
    paper_doi = None
    for p in papers:
        if p["paper_id"] == paper_id:
            paper_doi = p.get("paper_doi", "")
            break

    count = store.delete_paper(paper_id)

    # Clean up ingestion log and project associations
    if paper_doi:
        log.delete(paper_doi)
        pm.remove_paper_from_all(paper_doi)

    return {"paper_id": paper_id, "deleted_chunks": count}
```

**Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_list_papers_endpoint.py -v`
Expected: All PASS

**Step 5: Run existing tests to check for regressions**

Run: `uv run pytest tests/test_api.py -v`
Expected: Existing API tests may need updates since `_get_project_manager` changed — fix if needed.

**Step 6: Commit**

```bash
git add backend/management/router.py tests/test_list_papers_endpoint.py
git commit -m "refactor: GET /papers reads from catalog + ingestion log"
```

---

### Task 6: Update ingestion router to write `core_papers.json` and project papers

**Files:**
- Modify: `backend/ingestion/router.py:1-253`
- Test: `tests/test_ingestion_catalog_sync.py` (create)

**Step 1: Write the failing tests**

Create `tests/test_ingestion_catalog_sync.py`:

```python
import json
from unittest.mock import patch, MagicMock, AsyncMock
from pathlib import Path
from backend.ingestion.catalog import PaperCatalog
from backend.management.projects import ProjectManager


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
```

**Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_ingestion_catalog_sync.py -v`
Expected: FAIL — `_append_to_catalog` does not exist

**Step 3: Write implementation**

Modify `backend/ingestion/router.py`. Replace `_append_to_paper_list` with `_append_to_catalog`, and update upload/doi endpoints to also write project papers:

At the top, update imports — replace the `SKALA_PAPERS_PATH` and `_append_to_paper_list` section with:

```python
from backend.ingestion.catalog import PaperCatalog
from backend.ingestion.dependencies import get_catalog, get_ingestion_log, get_project_manager, get_store
```

Remove the `SKALA_PAPERS_PATH` constant and the entire `_append_to_paper_list` function (lines 22-78).

Add the new function:

```python
def _append_to_catalog(catalog: PaperCatalog, result: dict) -> None:
    """Append a successfully ingested paper to the catalog.

    Deduplicates by DOI. Skips papers with no DOI or zero chunks.
    """
    doi = result.get("doi")
    if not doi or result.get("chunks", 0) == 0 or result.get("duplicate"):
        return

    authors_abbreviated = []
    for author in result.get("authors", []):
        if "," in author:
            parts = author.split(",", 1)
            family = parts[0].strip()
            given = parts[1].strip()
            initials = "".join(w[0].upper() for w in given.split() if w)
            authors_abbreviated.append(f"{family} {initials}")
        else:
            authors_abbreviated.append(author)

    catalog.append({
        "doi": doi,
        "title": result.get("title", ""),
        "year": result.get("year", 0),
        "journal": result.get("journal", ""),
        "authors": authors_abbreviated,
        "source": "manual",
        "author_position": "n/a",
        "pmid": "",
    })
```

Update `upload_pdf` endpoint:

```python
@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    project: str | None = Query(None),
    force: bool = Query(False),
):
    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)
    dest = backend.config.settings.raw_dir / file.filename
    content = await file.read()
    dest.write_bytes(content)
    result = await _ingest_pdf(dest, project=project, force=force)
    _append_to_catalog(get_catalog(), result)
    if project and result.get("doi") and result.get("chunks", 0) > 0 and not result.get("duplicate"):
        get_project_manager().add_paper(project, result["doi"])
    return result
```

Update `add_by_doi` endpoint similarly:

```python
@router.post("/doi")
async def add_by_doi(body: dict):
    doi_input = body.get("doi", "")
    project = body.get("project")
    force = body.get("force", False)
    doi = extract_doi(doi_input)
    if not doi:
        return {"error": "Invalid DOI"}

    pdf_path = await fetch_pdf_for_doi(doi)
    if not pdf_path:
        return {"error": "Could not fetch PDF from any open-access source. Please upload manually.", "doi": doi}

    result = await _ingest_pdf(pdf_path, project=project, doi=doi, force=force)
    _append_to_catalog(get_catalog(), result)
    if project and result.get("doi") and result.get("chunks", 0) > 0 and not result.get("duplicate"):
        get_project_manager().add_paper(project, result["doi"])
    return result
```

**Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_ingestion_catalog_sync.py -v`
Expected: All PASS

**Step 5: Run full test suite**

Run: `uv run pytest tests/ -v`
Expected: All pass (fix any import issues from removing `SKALA_PAPERS_PATH`)

**Step 6: Commit**

```bash
git add backend/ingestion/router.py tests/test_ingestion_catalog_sync.py
git commit -m "refactor: ingestion router writes to PaperCatalog and project papers"
```

---

### Task 7: Update `bulk_ingest.py` to use `data/core_papers.json`

**Files:**
- Modify: `scripts/bulk_ingest.py:103-117` (load/save functions)
- Modify: `scripts/bulk_ingest.py:149-173` (phase_discover)
- Modify: `scripts/bulk_ingest.py:179-209` (phase_backbone)

**Step 1: Update `load_skala_papers` and `save_skala_papers`**

Replace `load_skala_papers` (lines 103-109) and `save_skala_papers` (lines 112-117) with:

```python
def load_core_papers() -> list[dict]:
    """Load the master paper list from data/core_papers.json."""
    import backend.config
    path = backend.config.settings.core_papers_path
    if not path.exists():
        # Fallback: try legacy skala_papers.json
        legacy = SCRIPTS_DIR / "skala_papers.json"
        if legacy.exists():
            with open(legacy) as f:
                return json.load(f)
        return []
    with open(path) as f:
        return json.load(f)


def save_core_papers(papers: list[dict]) -> None:
    """Save the master paper list to data/core_papers.json."""
    import backend.config
    path = backend.config.settings.core_papers_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(papers, f, indent=2, ensure_ascii=False)
    logger.info("Saved %d papers to %s", len(papers), path)
```

**Step 2: Update all references in `bulk_ingest.py`**

Replace all occurrences of `load_skala_papers` with `load_core_papers` and `save_skala_papers` with `save_core_papers`. These appear in:
- `phase_discover` (lines 170-171)
- `phase_backbone` (lines 207-208)
- `phase_download` (line 275)
- `main()` (lines 448-449)

Also update the backbone save path in `phase_backbone` — save raw backbone results to `data/` instead of `scripts/`:

```python
    # Save raw backbone results (for reference)
    import backend.config
    backbone_path = backend.config.settings.data_dir / "backbone_papers.json"
```

**Step 3: Test manually**

Run: `uv run python scripts/bulk_ingest.py --skip-discover --skip-backbone --skip-download --dry-run`
Expected: Should load from either data/core_papers.json or fall back to scripts/skala_papers.json

**Step 4: Commit**

```bash
git add scripts/bulk_ingest.py
git commit -m "refactor: bulk_ingest reads/writes data/core_papers.json"
```

---

### Task 8: Write migration script

**Files:**
- Create: `scripts/migrate_metadata.py`

**Step 1: Write the migration script**

Create `scripts/migrate_metadata.py`:

```python
"""One-time migration: unify paper metadata into layered catalog.

Merges scripts/skala_papers.json + scripts/backbone_papers.json -> data/core_papers.json
Migrates data/projects.json -> data/projects/{name}/config.json + papers.json
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent


def migrate():
    import backend.config

    data_dir = backend.config.settings.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)

    # --- Phase 1: Merge paper catalogs ---
    core_papers_path = backend.config.settings.core_papers_path

    skala_path = SCRIPTS_DIR / "skala_papers.json"
    backbone_path = SCRIPTS_DIR / "backbone_papers.json"

    all_papers: list[dict] = []
    seen_dois: set[str] = set()

    for source_path, label in [(skala_path, "skala"), (backbone_path, "backbone")]:
        if not source_path.exists():
            logger.info("Skipping %s (not found)", source_path)
            continue
        with open(source_path) as f:
            papers = json.load(f)
        added = 0
        for p in papers:
            doi = p.get("doi", "").lower().strip()
            if doi and doi not in seen_dois:
                seen_dois.add(doi)
                all_papers.append(p)
                added += 1
        logger.info("Loaded %d papers from %s (%d new)", len(papers), label, added)

    core_papers_path.parent.mkdir(parents=True, exist_ok=True)
    with open(core_papers_path, "w") as f:
        json.dump(all_papers, f, indent=2, ensure_ascii=False)
    logger.info("Wrote %d papers to %s", len(all_papers), core_papers_path)

    # --- Phase 2: Migrate projects ---
    old_projects_path = data_dir / "projects.json"
    projects_dir = backend.config.settings.projects_dir

    if old_projects_path.exists():
        with open(old_projects_path) as f:
            old_projects = json.load(f)
        for proj in old_projects:
            name = proj["name"]
            proj_dir = projects_dir / name
            proj_dir.mkdir(parents=True, exist_ok=True)
            (proj_dir / "config.json").write_text(json.dumps(proj, indent=2))
            papers_file = proj_dir / "papers.json"
            if not papers_file.exists():
                papers_file.write_text("[]")
            logger.info("Migrated project: %s", name)
        logger.info("Migrated %d projects", len(old_projects))
    else:
        logger.info("No projects.json found, skipping project migration")

    logger.info("Migration complete!")


if __name__ == "__main__":
    migrate()
```

**Step 2: Test the migration**

Run: `uv run python scripts/migrate_metadata.py`
Expected: Creates `data/core_papers.json` with merged papers, migrates any existing projects

**Step 3: Verify the output**

Run: `cat data/core_papers.json | python -c "import json,sys; papers=json.load(sys.stdin); print(f'{len(papers)} papers'); print(set(p.get(\"source\",\"?\") for p in papers))"`
Expected: Shows paper count and sources (skala, backbone)

**Step 4: Commit**

```bash
git add scripts/migrate_metadata.py
git commit -m "feat: add one-time metadata migration script"
```

---

### Task 9: Update frontend `PaperInfo` to include new fields

**Files:**
- Modify: `frontend/src/api.ts:19-27`
- Modify: `frontend/src/components/PaperList.tsx:59-76`

**Step 1: Update `PaperInfo` interface**

In `frontend/src/api.ts`, update the `PaperInfo` interface:

```typescript
export interface PaperInfo {
  paper_id: string;
  paper_title: string;
  paper_authors: string;
  paper_year: number;
  paper_doi: string;
  paper_journal: string;
  chunk_count: number;
  created_at: string;
  source: string;
}
```

Remove `projects: string;` — project membership is now managed server-side.

**Step 2: Update `PaperList` to show DOI and journal**

In `frontend/src/components/PaperList.tsx`, add a Journal column header after Authors and display journal + DOI link:

Update the table header to add Journal between Authors and Year:

```tsx
<th style={{ padding: "0.5rem" }}>Journal</th>
```

And in the table body, add a journal cell after authors:

```tsx
<td style={{ padding: "0.5rem", fontSize: "0.9em", color: "#555" }}>{p.paper_journal}</td>
```

**Step 3: Verify frontend builds**

Run: `cd frontend && npm run build`
Expected: Build succeeds

**Step 4: Commit**

```bash
git add frontend/src/api.ts frontend/src/components/PaperList.tsx
git commit -m "feat: update frontend PaperInfo to include doi, journal, source"
```

---

### Task 10: Update existing tests and run full suite

**Files:**
- Modify: `tests/test_api.py` (update project manager usage)
- Run: `tests/` (full suite)

**Step 1: Fix `test_api.py`**

The existing API tests create projects via HTTP endpoints. Since `ProjectManager` now takes a directory instead of a file path, we need to ensure `backend.config.settings.projects_dir` is set correctly for tests. The tests use the app directly, so they'll use whatever `settings.projects_dir` points to.

Check if `test_api.py` needs updates — it calls `POST /projects` which now uses `get_project_manager()` from dependencies. This should work if settings are configured. If tests fail, mock `get_project_manager` or set `settings.projects_dir` to a temp directory.

**Step 2: Run full test suite**

Run: `uv run pytest tests/ -v`

Fix any failures. Common issues:
- Old `test_projects.py` tests expecting file-based ProjectManager (already updated in Task 3)
- `test_api.py` tests that depend on `projects_path` (now `projects_dir`)
- Import errors from removed `_append_to_paper_list` or `SKALA_PAPERS_PATH`

**Step 3: Commit fixes**

```bash
git add tests/
git commit -m "fix: update tests for new metadata tracking architecture"
```

---

### Task 11: Remove legacy code and clean up

**Files:**
- Modify: `backend/config.py` — remove `projects_path` property if no longer used
- Modify: `backend/ingestion/store.py` — keep `list_papers()` but it's no longer called by the library endpoint
- Delete: references to `SKALA_PAPERS_PATH` in `backend/ingestion/router.py` (already done in Task 6)

**Step 1: Check for remaining references to old paths**

Search for `skala_papers.json`, `projects_path`, `_append_to_paper_list`, `SKALA_PAPERS_PATH` across backend:

Run: `grep -rn "skala_papers\|SKALA_PAPERS_PATH\|_append_to_paper_list" backend/`

Remove any remaining references.

**Step 2: Remove `projects_path` from config if unused**

If nothing references `settings.projects_path` anymore, remove the property from `backend/config.py:38-40`.

**Step 3: Run full test suite**

Run: `uv run pytest tests/ -v`
Expected: All pass

**Step 4: Commit**

```bash
git add -u
git commit -m "chore: remove legacy metadata paths and dead code"
```

---

### Task 12: Manual end-to-end verification

**Step 1: Run migration**

```bash
uv run python scripts/migrate_metadata.py
```

**Step 2: Start the server**

```bash
uv run uvicorn backend.main:app --reload --port 8001
```

**Step 3: Verify library endpoint**

```bash
curl http://localhost:8001/papers | python -m json.tool | head -20
```

Expected: Returns papers with `paper_doi`, `paper_journal`, `source`, `chunk_count` fields

**Step 4: Verify project creation**

```bash
curl -X POST http://localhost:8001/projects -H 'Content-Type: application/json' -d '{"name": "test-proj"}'
```

Check that `data/projects/test-proj/config.json` and `papers.json` were created.

**Step 5: Verify project-filtered library**

```bash
curl 'http://localhost:8001/papers?project=test-proj' | python -m json.tool | head -5
```

Expected: Returns all ingested core papers (visible to all projects)

**Step 6: Clean up test project**

```bash
curl -X DELETE http://localhost:8001/projects/test-proj
```

**Step 7: Commit any fixes**

```bash
git add -u && git commit -m "fix: end-to-end verification fixes"
```
