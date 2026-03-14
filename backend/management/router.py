from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import backend.config
from backend.auth.dependencies import get_current_user, get_optional_user
from backend.ingestion.dependencies import get_auth_db, get_catalog, get_ingestion_log, get_project_manager, get_store
from backend.models import CORE_MARKER

logger = logging.getLogger(__name__)

router = APIRouter(tags=["management"])


def _unlink_pdf(doi: str) -> None:
    """Delete the cached PDF for a DOI, if it exists."""
    doi_filename = doi.replace("/", "_") + ".pdf"
    pdf_path = backend.config.settings.raw_dir / doi_filename
    if pdf_path.exists():
        pdf_path.unlink()


def _require_project_exists(name: str) -> None:
    """Raise 404 if the project does not exist on disk."""
    pm = get_project_manager()
    if pm.get(name) is None:
        raise HTTPException(status_code=404, detail=f"Project '{name}' does not exist")


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    description: str = ""


class AddMemberRequest(BaseModel):
    username: str


class TransferCreatorRequest(BaseModel):
    new_creator_id: int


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
async def list_projects(user: dict = Depends(get_current_user)):
    pm = get_project_manager()
    all_projects = pm.list_all()
    if user.get("is_admin"):
        return all_projects
    db = get_auth_db()
    user_projects = set(db.get_user_projects(user["sub"]))
    return [p for p in all_projects if p["name"] in user_projects]


@router.post("/projects")
async def create_project(req: CreateProjectRequest, user: dict = Depends(get_current_user)):
    pm = get_project_manager()
    try:
        result = pm.create(req.name, req.description or "")
    except ValueError:
        raise HTTPException(status_code=409, detail=f"Project '{req.name}' already exists")
    db = get_auth_db()
    try:
        db.add_project_member(req.name, user["sub"], is_creator=True)
    except Exception:
        pm.delete(req.name)
        raise
    return result


def cleanup_project_papers(name: str) -> int:
    """Remove store/log/PDF artifacts for papers belonging to a project.

    For papers exclusive to this project, performs a full delete (Chroma, BM25,
    ingestion log, raw PDF).  For shared papers, just removes the project tag.
    Returns the number of papers fully deleted.
    """
    pm = get_project_manager()
    store = get_store()
    log = get_ingestion_log()

    project_dois = pm.get_paper_dois(name)
    deleted_papers = 0
    for doi in project_dois:
        existing = store.find_paper_by_doi(doi)
        if not existing:
            continue
        p = existing
        projects = p.get("projects", [])
        if projects == [name]:
            # Paper only in this project — full delete
            store.delete_paper(p["paper_id"])
            doi = p.get("paper_doi", "")
            if doi:
                log.delete(doi)
                doi_filename = doi.replace("/", "_") + ".pdf"
                pdf_path = backend.config.settings.raw_dir / doi_filename
                if pdf_path.exists():
                    pdf_path.unlink()
            deleted_papers += 1
        else:
            # Paper shared with other projects/core — just remove this project
            store.remove_project_from_paper(p["paper_id"], name)
    return deleted_papers


@router.delete("/projects/{name}")
async def delete_project(name: str, user: dict = Depends(get_current_user)):
    _require_project_exists(name)
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_creator(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Only the project creator or admin can delete")

    deleted_papers = cleanup_project_papers(name)

    pm = get_project_manager()
    deleted = pm.delete(name)
    if deleted:
        db.delete_project_members(name)
    return {"deleted": deleted, "deleted_papers": deleted_papers}


@router.get("/papers")
async def list_papers(
    project: str | None = None,
    scope: str | None = None,
    user: dict | None = Depends(get_optional_user),
):
    db = get_auth_db()
    # Anonymous users can only see core papers
    if user is None:
        return _build_paper_list(scope="core")
    # Core scope -- anyone logged in can see
    if scope == "core":
        return _build_paper_list(scope="core")
    # Project scope requires existence + membership
    if project is not None:
        _require_project_exists(project)
        if not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
        return _build_paper_list(project=project)
    # No scope/project filter -- return core + user's projects
    if user.get("is_admin"):
        return _build_paper_list()
    user_projects = db.get_user_projects(user["sub"])
    papers = _build_paper_list(scope="core")
    seen_ids = {p["paper_id"] for p in papers}
    for proj_name in user_projects:
        proj_papers = _build_paper_list(project=proj_name)
        for p in proj_papers:
            if p["paper_id"] not in seen_ids:
                papers.append(p)
                seen_ids.add(p["paper_id"])
    return papers


@router.delete("/papers/{paper_id}")
async def delete_paper(
    paper_id: str,
    project: str | None = Query(None),
    user: dict = Depends(get_current_user),
):
    store = get_store()
    log = get_ingestion_log()
    pm = get_project_manager()
    db = get_auth_db()

    # Find the paper and its project associations
    papers = store.list_papers()
    paper_doi = None
    for p in papers:
        if p["paper_id"] == paper_id:
            paper_doi = p.get("paper_doi", "")
            break

    if paper_doi is None:
        raise HTTPException(status_code=404, detail="Paper not found")

    existing = store.find_paper_by_doi(paper_doi) if paper_doi else None
    paper_projects = existing.get("projects", []) if existing else []
    is_core = CORE_MARKER in paper_projects
    non_core_projects = [pp for pp in paper_projects if pp != CORE_MARKER]
    locations = (["Core Library"] if is_core else []) + non_core_projects
    is_shared = len(locations) > 1

    # Shared paper without explicit project scope → 409
    if is_shared and not project:
        raise HTTPException(
            status_code=409,
            detail=f"Paper exists in multiple locations: {locations}. Specify ?project= to remove from one.",
        )

    # Scoped removal: remove paper from a specific project only (when truly shared)
    if project and is_shared:
        # Authorization: admin or member of the target project
        if not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
        # Verify the paper is actually in this project
        if project not in non_core_projects:
            raise HTTPException(status_code=404, detail=f"Paper not found in project '{project}'")
        store.remove_project_from_paper(paper_id, project)
        pm.remove_paper(project, paper_doi)
        return {"paper_id": paper_id, "removed_from": project}

    # Single-location paper (or ?project= targeting the only location): full delete
    # When ?project= is given for the paper's sole project, authorize against that project
    if project:
        if not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
        if project not in non_core_projects:
            raise HTTPException(status_code=404, detail=f"Paper not found in project '{project}'")
    elif not user.get("is_admin"):
        if is_core:
            raise HTTPException(status_code=403, detail="Only admin can delete core papers")
        authorized = any(db.is_project_member(proj_name, user["sub"]) for proj_name in non_core_projects)
        if not authorized:
            raise HTTPException(status_code=403, detail="Not authorized to delete this paper")

    # Remove metadata first (reversible / idempotent), then delete chunks
    # last (irreversible).  If any metadata step fails, abort before touching
    # chunks so the paper remains searchable and the delete can be retried.
    if paper_doi:
        for label, fn in [
            ("ingestion log", lambda: log.delete(paper_doi)),
            ("catalog", lambda: get_catalog().remove(paper_doi)),
            ("project metadata", lambda: pm.remove_paper_from_all(paper_doi)),
            ("PDF file", lambda: _unlink_pdf(paper_doi)),
        ]:
            try:
                fn()
            except Exception as e:
                logger.error("Paper delete aborted: %s cleanup failed for %s: %s", label, paper_doi, e)
                return {
                    "paper_id": paper_id,
                    "deleted_chunks": 0,
                    "warnings": [f"Delete aborted: {label} cleanup failed ({e}). Paper is still searchable."],
                }

    count = store.delete_paper(paper_id)
    return {"paper_id": paper_id, "deleted_chunks": count}


# -- Member management --


@router.get("/projects/{name}/members")
async def list_members(name: str, user: dict = Depends(get_current_user)):
    _require_project_exists(name)
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_member(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Not a member of this project")
    return db.list_project_members(name)


@router.post("/projects/{name}/members")
async def add_member(name: str, req: AddMemberRequest, user: dict = Depends(get_current_user)):
    _require_project_exists(name)
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_creator(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Only the project creator or admin can add members")
    target = db.get_user_by_username(req.username)
    if target is None:
        raise HTTPException(status_code=404, detail=f"User '{req.username}' not found")
    try:
        db.add_project_member(name, target["id"])
    except ValueError:
        raise HTTPException(status_code=409, detail="User is already a member")
    return {"added": req.username}


@router.post("/projects/{name}/transfer")
async def transfer_creator(name: str, req: TransferCreatorRequest, user: dict = Depends(get_current_user)):
    """Creator picks a new creator and leaves the project. Admin can also transfer."""
    _require_project_exists(name)
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_creator(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Only the project creator or admin can transfer")
    if req.new_creator_id == user["sub"]:
        raise HTTPException(status_code=400, detail="Cannot transfer ownership to yourself")
    if not db.is_project_member(name, req.new_creator_id):
        raise HTTPException(status_code=400, detail="New creator must be an existing member")
    caller_is_creator = db.is_project_creator(name, user["sub"])
    db.transfer_creator(name, req.new_creator_id)
    # Creator stepping down: remove them from the project
    if caller_is_creator and not user.get("is_admin"):
        db.remove_project_member(name, user["sub"])
    new_creator = db.get_user(req.new_creator_id)
    return {"new_creator": new_creator["username"], "caller_removed": caller_is_creator and not user.get("is_admin")}


@router.delete("/projects/{name}/members/{user_id}")
async def remove_member(name: str, user_id: int, new_creator_id: int | None = None, user: dict = Depends(get_current_user)):
    _require_project_exists(name)
    db = get_auth_db()
    if not user.get("is_admin") and not db.is_project_creator(name, user["sub"]):
        raise HTTPException(status_code=403, detail="Only the project creator or admin can remove members")

    # Creator cannot kick themselves — they must delete the project instead
    if db.is_project_creator(name, user_id) and user["sub"] == user_id:
        raise HTTPException(status_code=400, detail="Creator cannot remove themselves. Delete the project instead.")

    # Kicking the creator (only admin can reach here) — transfer or delete
    if db.is_project_creator(name, user_id):
        db.remove_project_member(name, user_id)
        members = db.list_project_members(name)
        if members:
            # Use admin's choice if valid, otherwise fall back to earliest member
            chosen = next((m for m in members if m["id"] == new_creator_id), None) if new_creator_id else None
            new_creator = chosen or members[0]
            db.transfer_creator(name, new_creator["id"])
            return {"removed": user_id, "new_creator": new_creator["username"]}
        else:
            # No members left — clean up papers, then delete the project entirely
            deleted_papers = cleanup_project_papers(name)
            pm = get_project_manager()
            pm.delete(name)
            db.delete_project_members(name)
            return {"removed": user_id, "project_deleted": True, "deleted_papers": deleted_papers}

    db.remove_project_member(name, user_id)
    return {"removed": user_id}
