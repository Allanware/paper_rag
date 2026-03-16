from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.auth.dependencies import get_current_user, get_optional_user
from backend.ingestion.dependencies import get_auth_db, get_paper_service, get_project_manager

logger = logging.getLogger(__name__)

router = APIRouter(tags=["management"])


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


# ---------------------------------------------------------------------------
# Helpers — used by endpoints and tests
# ---------------------------------------------------------------------------

def _build_paper_list(
    project: str | None = None,
    scope: str | None = None,
) -> list[dict]:
    """Delegates to PaperService.list_papers."""
    return get_paper_service().list_papers(project=project, scope=scope)


def cleanup_project_papers(name: str) -> int:
    """Delegates to PaperService.cleanup_project_papers."""
    return get_paper_service().cleanup_project_papers(name)


# ---------------------------------------------------------------------------
# Project endpoints
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Paper endpoints
# ---------------------------------------------------------------------------


@router.get("/papers")
async def list_papers(
    project: str | None = None,
    scope: str | None = None,
    user: dict | None = Depends(get_optional_user),
):
    db = get_auth_db()
    if user is None:
        return _build_paper_list(scope="core")
    if scope == "core":
        return _build_paper_list(scope="core")
    if project is not None:
        _require_project_exists(project)
        if not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
        return _build_paper_list(project=project)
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
    service = get_paper_service()
    outcome = service.delete_paper(paper_id, project=project, user=user)
    return outcome._serialize()


# ---------------------------------------------------------------------------
# Member management
# ---------------------------------------------------------------------------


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

    if db.is_project_creator(name, user_id) and user["sub"] == user_id:
        raise HTTPException(status_code=400, detail="Creator cannot remove themselves. Delete the project instead.")

    if db.is_project_creator(name, user_id):
        db.remove_project_member(name, user_id)
        members = db.list_project_members(name)
        if members:
            # Validate new_creator_id if provided
            if new_creator_id is not None:
                chosen = next((m for m in members if m["id"] == new_creator_id), None)
                if chosen is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Requested new creator {new_creator_id} is not a member of this project",
                    )
                new_creator = chosen
            else:
                new_creator = members[0]
            db.transfer_creator(name, new_creator["id"])
            return {"removed": user_id, "new_creator": new_creator["username"]}
        else:
            deleted_papers = cleanup_project_papers(name)
            pm = get_project_manager()
            pm.delete(name)
            db.delete_project_members(name)
            return {"removed": user_id, "project_deleted": True, "deleted_papers": deleted_papers}

    # Non-creator removal: verify they are actually a member
    if not db.is_project_member(name, user_id):
        raise HTTPException(status_code=404, detail=f"User {user_id} is not a member of this project")
    db.remove_project_member(name, user_id)
    return {"removed": user_id}
