# Paper Metadata Tracking Design

## Problem

Paper metadata is tracked across multiple disconnected files:
- `scripts/skala_papers.json` — core Skala lab papers, also receives manual uploads
- `scripts/backbone_papers.json` — frequently cited non-Skala papers
- `scripts/ingestion_results.json` — one-time bulk ingestion outcomes
- `backend/ingestion/ingestion_log.py` — per-DOI ingestion records
- ChromaDB chunk metadata — the frontend reconstructs paper lists by scanning all chunks

This causes: no single paper catalog, no clear separation between "known papers" and "ingested papers", manual uploads mixing with discovery data, and the frontend having no access to papers that exist but haven't been ingested.

## Design: Layered Catalog

Three data layers, each answering one question:

| Layer | Question | File |
|-------|----------|------|
| Paper catalog | "What papers do we know about?" | `data/core_papers.json` |
| Ingestion log | "Was this paper successfully ingested?" | `data/ingestion_log.json` |
| Project papers | "What extra papers belong to this project?" | `data/projects/{name}/papers.json` |

### Data Layout

```
data/
  core_papers.json              # All known papers (skala + backbone + manual)
  ingestion_log.json            # Ingestion outcomes per DOI (exists today)
  projects/
    {project-name}/
      config.json               # {name, description, created_date}
      papers.json               # ["10.1234/extra-upload", ...] project-specific DOIs
```

### core_papers.json

Unified catalog replacing `skala_papers.json` and `backbone_papers.json`. Written by discovery scripts (bulk) and the ingestion router (manual uploads).

```json
[
  {
    "doi": "10.1002/lsm.10239",
    "title": "Investigation of fiber-optic probe designs...",
    "year": 2004,
    "journal": "Lasers in surgery and medicine",
    "authors": ["Skala MC", "Palmer GM", "..."],
    "source": "skala",
    "author_position": "first",
    "pmid": "14755422"
  }
]
```

The `source` field distinguishes origin: `"skala"`, `"backbone"`, or `"manual"`.

### ingestion_log.json

Already exists. Keyed by DOI. Tracks all ingestion attempts regardless of source or project. Records status (success/failed/partial), chunk_count, title, filename, timestamp, warnings, and errors.

### projects/{name}/papers.json

A flat list of DOIs for papers uploaded specifically to this project. Core papers are NOT listed here — they are visible to all projects via query scope inclusion.

### projects/{name}/config.json

Project metadata: name, description, created_date. Replaces entries in the old `data/projects.json`.

## Component Responsibilities

| Component | Reads | Writes |
|-----------|-------|--------|
| `discover_core.py` | — | `data/core_papers.json` |
| `discover_backbone.py` | core_papers.json | `data/core_papers.json` (appends backbone) |
| `bulk_ingest.py` | core_papers.json | ingestion_log.json |
| `ingestion/router.py` | ingestion_log.json, core_papers.json | ingestion_log.json, core_papers.json (manual uploads), project papers.json |
| `management/router.py` | ingestion_log.json, core_papers.json, project papers.json | project config.json, project papers.json |

## API Changes

### GET /papers?project=X (library endpoint)

New logic:
1. Load `core_papers.json` — all known papers
2. Cross-reference with `ingestion_log.json` — keep only status == "success"
3. If project filter: include papers that are in core_papers (visible to all) UNION papers in `projects/{name}/papers.json` (project-specific)
4. Enrich with ingestion_log data (chunk_count, timestamp)
5. Return enriched paper list

The endpoint no longer scans ChromaDB chunks to reconstruct paper lists.

### POST /papers (upload) and POST /papers/doi

After successful ingestion:
1. Record in ingestion_log (already happens)
2. Append to `core_papers.json` with `"source": "manual"` (dedup by DOI)
3. If a project was specified, add DOI to `data/projects/{name}/papers.json`

### POST /projects (create)

1. Create `data/projects/{name}/config.json` with metadata
2. Create empty `data/projects/{name}/papers.json` (`[]`)
3. Core papers are automatically visible (no explicit enrollment needed)

### DELETE /papers/{paper_id}

1. Remove from ChromaDB + BM25 (already happens)
2. Update ingestion_log status or remove entry
3. Remove DOI from any project papers.json files

## ProjectManager Refactor

Moves from single `projects.json` to per-project directories:

```python
class ProjectManager:
    def __init__(self, projects_dir: Path):
        self._dir = projects_dir

    def create(self, name, description=""):
        # Create data/projects/{name}/ with config.json + papers.json

    def list_all(self):
        # Scan data/projects/*/config.json

    def delete(self, name):
        # Remove data/projects/{name}/ directory

    def add_paper(self, project, doi):
        # Append DOI to data/projects/{project}/papers.json (dedup)

    def remove_paper(self, project, doi):
        # Remove DOI from data/projects/{project}/papers.json

    def get_paper_dois(self, project):
        # Read data/projects/{project}/papers.json
```

## Query Scoping

When a user queries within a project:
- Core papers (ingested) are always searchable — they are global
- Project-specific uploads are also searchable
- This means ChromaDB chunk metadata `projects` field is only used for project-specific uploads, not for core papers

This requires a change to the search logic: instead of filtering by `projects` metadata in ChromaDB, the search should either (a) not filter by project at all (search all chunks), or (b) filter by project for project-specific papers but always include core paper chunks.

Simplest approach: remove project-based filtering from ChromaDB search entirely. All ingested papers are searchable. Project membership only affects what the library page shows.

## Migration

One-time migration script:
1. Merge `scripts/skala_papers.json` + `scripts/backbone_papers.json` → `data/core_papers.json`
2. Move `data/projects.json` entries → `data/projects/{name}/config.json` + empty `papers.json`
3. Existing `data/ingestion_log.json` stays as-is
4. Update `bulk_ingest.py` to read/write `data/core_papers.json`
5. Remove `_append_to_paper_list` from `ingestion/router.py`, replace with catalog write
6. Update config.py settings paths
