from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path

import bibtexparser
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

import backend.config
from backend.auth.dependencies import get_current_user
from backend.ingestion.dependencies import get_metadata_db, get_paper_service
from backend.ingestion.metadata import extract_doi
from backend.models import IngestResult, PaperScope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["papers"])

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB

# Limit concurrent ingestion jobs per worker. Parsing and embedding are
# CPU-bound — running multiple simultaneously starves them all.
# One semaphore per event loop (i.e. per uvicorn worker).
_ingestion_semaphore = asyncio.Semaphore(1)


async def _run_job(
    job_id: str,
    pdf_path: Path | None,
    scope: PaperScope,
    *,
    doi: str | None = None,
    force: bool = False,
    temp_dest: Path | None = None,
) -> None:
    """Background task: run ingestion and write progress to the job table."""
    async with _ingestion_semaphore:
        db = get_metadata_db()

        def on_stage(stage: str, status: str) -> None:
            try:
                db.job_update_stage(job_id, stage, status)
            except Exception:
                logger.exception("Failed to update job %s stage %s", job_id, stage)

        try:
            service = get_paper_service()
            result = await service.ingest_and_route(
                pdf_path, scope, doi=doi, force=force, on_stage=on_stage,
            )

            # File cleanup / rename (same as old synchronous upload_pdf)
            if temp_dest is not None:
                if isinstance(result, IngestResult):
                    rdoi = result.doi
                    if rdoi and temp_dest.exists():
                        doi_filename = rdoi.replace("/", "_") + ".pdf"
                        doi_dest = temp_dest.parent / doi_filename
                        try:
                            if doi_dest != temp_dest:
                                temp_dest.replace(doi_dest)
                        except OSError as e:
                            logger.error("PDF rename %s -> %s failed: %s", temp_dest, doi_dest, e)
                else:
                    if temp_dest.exists():
                        temp_dest.unlink()

            serialized = result._serialize()
            db.job_complete(job_id, json.dumps(serialized))
        except Exception as exc:
            logger.exception("Background ingestion job %s failed", job_id)
            db.job_fail(job_id, str(exc))
            # Clean up temp file on unexpected failure
        if temp_dest is not None and temp_dest.exists():
            temp_dest.unlink(missing_ok=True)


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

    # Create background job
    db = get_metadata_db()
    job_id = str(uuid.uuid4())
    db.job_create(job_id)
    asyncio.create_task(_run_job(job_id, dest, scope, force=force, temp_dest=dest))
    return {"job_id": job_id}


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

    # Create background job
    db = get_metadata_db()
    job_id = str(uuid.uuid4())
    db.job_create(job_id)
    asyncio.create_task(_run_job(job_id, None, scope, doi=doi, force=body.force))
    return {"job_id": job_id}


@router.get("/jobs/{job_id}")
async def get_job_status(job_id: str, user: dict = Depends(get_current_user)):
    db = get_metadata_db()
    job = db.job_get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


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
