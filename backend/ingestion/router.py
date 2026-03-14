from __future__ import annotations

import logging
import uuid

import bibtexparser
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

import backend.config
from backend.auth.dependencies import get_current_user
from backend.ingestion.dependencies import get_auth_db, get_catalog, get_ingestion_log, get_project_manager, get_store
from backend.ingestion.metadata import extract_doi
from backend.models import IngestResult
from backend.paper_service import PaperService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["papers"])

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB


@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    project: str | None = Query(None),
    core: bool = Query(False),
    force: bool = Query(False),
    user: dict = Depends(get_current_user),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted")

    service = PaperService(get_store(), get_ingestion_log(), get_catalog(), get_project_manager(), get_auth_db())
    scope = service.resolve_and_authorize(
        project=project, core=core, force=force, user=user,
    )

    # Write upload to temp file with size cap
    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)
    upload_id = str(uuid.uuid4())
    dest = backend.config.settings.raw_dir / f"_upload_{upload_id}.pdf"
    size = 0
    try:
        with open(dest, "wb") as f:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    break
                f.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    if size > MAX_UPLOAD_BYTES:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=413, detail="File too large. Maximum PDF size is 100 MB.")

    result = await service.ingest_and_route(dest, scope, force=force)

    # File cleanup / rename (HTTP-only concern)
    if isinstance(result, IngestResult):
        doi = result.doi
        if doi and dest.exists():
            doi_filename = doi.replace("/", "_") + ".pdf"
            doi_dest = dest.parent / doi_filename
            if doi_dest.exists() and doi_dest != dest:
                doi_dest.unlink()
            if not doi_dest.exists():
                dest.rename(doi_dest)
    else:
        # Duplicate, shared, moved-to-core, or error — remove temp file
        if dest.exists():
            dest.unlink()

    return result._serialize()


@router.post("/doi")
async def add_by_doi(body: dict, user: dict = Depends(get_current_user)):
    service = PaperService(get_store(), get_ingestion_log(), get_catalog(), get_project_manager(), get_auth_db())
    scope = service.resolve_and_authorize(
        project=body.get("project"),
        core=body.get("core", False),
        force=body.get("force", False),
        user=user,
    )

    doi = extract_doi(body.get("doi", ""))
    if not doi:
        raise HTTPException(status_code=400, detail="Invalid DOI")

    result = await service.ingest_and_route(
        None, scope, doi=doi, force=body.get("force", False),
    )
    return result._serialize()


@router.post("/bib")
async def parse_bib(
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
):
    """Parse a .bib file and return the list of entries with their DOIs."""
    if not file.filename or not file.filename.endswith(".bib"):
        raise HTTPException(status_code=400, detail="Only .bib files are accepted")

    max_bib_bytes = 1 * 1024 * 1024
    chunks = []
    size = 0
    while chunk := await file.read(64 * 1024):
        size += len(chunk)
        if size > max_bib_bytes:
            raise HTTPException(status_code=413, detail="File too large. Maximum .bib size is 1 MB.")
        chunks.append(chunk)
    content = b"".join(chunks).decode("utf-8", errors="replace")
    bib_db = bibtexparser.loads(content)

    entries: list[dict] = []
    for entry in bib_db.entries:
        raw_doi = entry.get("doi", "")
        doi = extract_doi(raw_doi)
        title = entry.get("title", entry.get("ID", "Unknown"))
        title = title.replace("{", "").replace("}", "")
        entries.append({
            "title": title,
            "doi": doi or None,
            "authors": entry.get("author", ""),
            "year": entry.get("year", ""),
        })

    return {"entries": entries}
