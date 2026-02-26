# Management

Project and paper CRUD operations.

## Files

| File | Responsibility |
|------|---------------|
| `projects.py` | `ProjectManager`: per-project directories (`data/projects/{name}/`), creates `config.json` + `papers.json` per project |
| `router.py` | API routes for `/projects` CRUD and `/papers` listing/deletion (reads catalog + ingestion log) |

## API endpoints

```
GET    /projects                  # List all projects
POST   /projects                  # Create project {"name", "description"}
DELETE /projects/{name}           # Delete project (not its papers)

GET    /papers                    # List papers (?project=X, ?scope=core)
GET    /papers/{id}               # Paper detail with section breakdown
DELETE /papers/{id}               # Full delete: ChromaDB + BM25 + log + catalog + project refs + PDF
PUT    /papers/{id}/projects      # Update project assignments
```

## Delete rules (scope-aware)

- Core Library view: delete button on core papers (full delete from all stores).
- Project view: delete button only on project-level papers (not on core papers shown in that view).
- All Papers view: no delete buttons (papers must be deleted from their owning scope).

## Library grouping

"All Papers" view groups papers into sections (Core Library, then each project) with headers and counts. Project view shows project papers first, then Core Library.
