from __future__ import annotations

import logging
import uuid

import bibtexparser
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

import backend.config
from backend.auth.dependencies import get_current_user
from backend.ingestion.dependencies import get_paper_service
from backend.ingestion.metadata import extract_doi
from backend.models import IngestResult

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

    service = get_paper_service()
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
            try:
                if doi_dest.exists() and doi_dest != dest:
                    doi_dest.unlink()
                if not doi_dest.exists():
                    dest.rename(doi_dest)
            except OSError as e:
                logger.error("PDF rename %s -> %s failed: %s", dest, doi_dest, e)
    else:
        # Duplicate, shared, moved-to-core, or error — remove temp file
        if dest.exists():
            dest.unlink()

    return result._serialize()


class DoiRequest(BaseModel):
    doi: str
    project: str | None = None
    core: bool = False
    force: bool = False


@router.post("/doi")
async def add_by_doi(body: DoiRequest, user: dict = Depends(get_current_user)):
    service = get_paper_service()
    scope = service.resolve_and_authorize(
        project=body.project,
        core=body.core,
        force=body.force,
        user=user,
    )

    doi = extract_doi(body.doi)
    if not doi:
        raise HTTPException(status_code=400, detail="Invalid DOI")

    result = await service.ingest_and_route(
        None, scope, doi=doi, force=body.force,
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
    try:
        bib_db = bibtexparser.loads(content)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to parse .bib file: {e}")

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
