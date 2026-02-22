from fastapi import APIRouter
from pydantic import BaseModel

import backend.config
from backend.ingestion.dependencies import get_store
from backend.management.projects import ProjectManager

router = APIRouter(tags=["management"])


def _get_project_manager() -> ProjectManager:
    return ProjectManager(backend.config.settings.projects_path)


class CreateProjectRequest(BaseModel):
    name: str
    description: str = ""


@router.get("/projects")
async def list_projects():
    return _get_project_manager().list_all()


@router.post("/projects")
async def create_project(req: CreateProjectRequest):
    return _get_project_manager().create(req.name, req.description)


@router.delete("/projects/{name}")
async def delete_project(name: str):
    deleted = _get_project_manager().delete(name)
    return {"deleted": deleted}


@router.get("/papers")
async def list_papers(project: str | None = None):
    store = get_store()
    papers = store.list_papers()
    if project:
        papers = [p for p in papers if project in p.get("projects", "")]
    return papers




@router.delete("/papers/{paper_id}")
async def delete_paper(paper_id: str):
    store = get_store()
    count = store.delete_paper(paper_id)
    return {"paper_id": paper_id, "deleted_chunks": count}
