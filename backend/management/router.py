from __future__ import annotations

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
    catalog_papers = catalog.list_all()

    if project:
        project_dois = {d.lower().strip() for d in pm.get_paper_dois(project)}
        candidate_dois = {p["doi"].lower().strip() for p in catalog_papers if p.get("doi")}
        candidate_dois |= project_dois
    else:
        candidate_dois = {p["doi"].lower().strip() for p in catalog_papers if p.get("doi")}

    all_records = log.all_records()
    ingested = {
        r["doi"]: r for r in all_records
        if r.get("doi") and r["status"] == "success" and r["doi"].lower().strip() in candidate_dois
    }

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

    papers = store.list_papers()
    paper_doi = None
    for p in papers:
        if p["paper_id"] == paper_id:
            paper_doi = p.get("paper_doi", "")
            break

    count = store.delete_paper(paper_id)

    if paper_doi:
        log.delete(paper_doi)
        pm.remove_paper_from_all(paper_doi)

    return {"paper_id": paper_id, "deleted_chunks": count}
