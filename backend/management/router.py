from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

import backend.config
from backend.ingestion.dependencies import get_catalog, get_ingestion_log, get_project_manager, get_store

router = APIRouter(tags=["management"])


class CreateProjectRequest(BaseModel):
    name: str
    description: str = ""


def _format_authors(authors_raw) -> str:
    if isinstance(authors_raw, list):
        if len(authors_raw) == 0:
            return "Unknown"
        elif len(authors_raw) == 1:
            return authors_raw[0]
        elif len(authors_raw) == 2:
            last1 = authors_raw[0].split(",")[0].split()[0] if authors_raw[0] else ""
            last2 = authors_raw[1].split(",")[0].split()[0] if authors_raw[1] else ""
            return f"{last1} & {last2}"
        else:
            last1 = authors_raw[0].split(",")[0].split()[0] if authors_raw[0] else ""
            return f"{last1} et al."
    return str(authors_raw)


def _build_paper_list(
    project: str | None = None,
    scope: str | None = None,
) -> list[dict]:
    """Build the paper list for the library endpoint.

    scope=core: only core catalog papers.
    project=X: core papers + project X papers.
    Neither (all): core papers + all project papers.
    Only papers with a successful ingestion log entry are returned.
    """
    catalog = get_catalog()
    log = get_ingestion_log()
    pm = get_project_manager()

    catalog_papers = catalog.list_all()

    # Build metadata lookup starting with catalog
    metadata_by_doi: dict[str, dict] = {}
    core_dois: set[str] = set()
    for p in catalog_papers:
        doi = (p.get("doi") or "").lower().strip()
        if doi:
            metadata_by_doi[doi] = p
            core_dois.add(doi)

    # Track which group each paper belongs to (doi -> group name)
    paper_group: dict[str, str] = {doi: "Core Library" for doi in core_dois}

    if scope == "core":
        candidate_dois = set(core_dois)
    elif project:
        candidate_dois = set(core_dois)
        for p in pm.get_papers(project):
            doi = (p.get("doi") or "").lower().strip()
            if doi:
                candidate_dois.add(doi)
                if doi not in core_dois:
                    paper_group[doi] = project
                    if doi not in metadata_by_doi:
                        metadata_by_doi[doi] = p
    else:
        candidate_dois = set(core_dois)
        for proj in pm.list_all():
            for p in pm.get_papers(proj["name"]):
                doi = (p.get("doi") or "").lower().strip()
                if doi:
                    candidate_dois.add(doi)
                    if doi not in core_dois:
                        paper_group[doi] = proj["name"]
                        if doi not in metadata_by_doi:
                            metadata_by_doi[doi] = p

    # Filter by successful ingestion
    all_records = log.all_records()
    ingested = {
        r["doi"].lower().strip(): r for r in all_records
        if r.get("doi") and r["status"] == "success" and r["doi"].lower().strip() in candidate_dois
    }

    result = []
    for doi, record in ingested.items():
        entry = metadata_by_doi.get(doi.lower().strip(), {})

        result.append({
            "paper_id": record.get("paper_id", ""),
            "paper_title": entry.get("title") or record.get("title", ""),
            "paper_authors": _format_authors(entry.get("authors", [])),
            "paper_year": entry.get("year") or record.get("year", 0),
            "paper_doi": doi,
            "paper_journal": entry.get("journal", ""),
            "chunk_count": record.get("chunk_count", 0),
            "created_at": record.get("timestamp", ""),
            "source": entry.get("source", "unknown"),
            "group": paper_group.get(doi.lower().strip(), "Core Library"),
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
async def list_papers(project: str | None = None, scope: str | None = None):
    return _build_paper_list(project=project, scope=scope)


@router.delete("/papers/{paper_id}")
async def delete_paper(paper_id: str):
    store = get_store()
    log = get_ingestion_log()
    pm = get_project_manager()

    papers = store.list_papers()
    paper_doi = None
    for p in papers:
        if p["paper_id"] == paper_id:
            paper_doi = p.get("paper_doi", "")
            break

    count = store.delete_paper(paper_id)

    if paper_doi:
        log.delete(paper_doi)
        get_catalog().remove(paper_doi)
        pm.remove_paper_from_all(paper_doi)

        # Remove PDF file from raw directory
        doi_filename = paper_doi.replace("/", "_") + ".pdf"
        pdf_path = backend.config.settings.raw_dir / doi_filename
        if pdf_path.exists():
            pdf_path.unlink()

    return {"paper_id": paper_id, "deleted_chunks": count}
