from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Query, UploadFile

import backend.config
from backend.ingestion.chunker import chunk_sections
from backend.ingestion.dependencies import get_catalog, get_ingestion_log, get_project_manager, get_store
from backend.ingestion.metadata import extract_doi, resolve_doi
from backend.ingestion.parser import parse_pdf
from backend.ingestion.pdf_fetcher import fetch_pdf_for_doi
from backend.models import ChunkMetadata, IngestionRecord, Paper

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["papers"])


def _build_project_paper(result: dict) -> dict | None:
    """Build a project paper entry from an ingestion result.

    Returns None if the result has no DOI, zero chunks, or is a duplicate.
    """
    doi = result.get("doi")
    if not doi or result.get("chunks", 0) == 0 or result.get("duplicate"):
        return None
    return {
        "doi": doi,
        "title": result.get("title", ""),
        "year": result.get("year", 0),
        "journal": result.get("journal", ""),
        "authors": result.get("authors", []),
        "source": "manual",
    }


def _route_paper(result: dict, *, project: str | None, core: bool) -> None:
    """Route a successfully ingested paper to the catalog or project papers.

    If core=True, append to core_papers.json.
    If project is set (and not core), append to project papers.json.
    """
    entry = _build_project_paper(result)
    if not entry:
        return
    if core:
        get_catalog().append(entry)
    elif project:
        get_project_manager().add_paper(project, entry)


async def _ingest_pdf(
    pdf_path: Path, project: str | None = None, doi: str | None = None, force: bool = False,
) -> dict:
    """Shared ingestion logic for PDF upload and DOI add."""
    warnings: list[str] = []
    log = get_ingestion_log()
    store = get_store()

    # Check for duplicate by DOI before expensive parsing
    if doi and not force:
        log_entry = log.get_by_doi(doi)
        if log_entry and log_entry["status"] == "success":
            return {
                "paper_id": log_entry["paper_id"],
                "title": log_entry["title"],
                "chunks": log_entry["chunk_count"],
                "duplicate": True,
                "message": f"Paper with DOI {doi} already exists.",
            }
        existing = store.find_paper_by_doi(doi)
        if existing:
            return {
                "paper_id": existing["paper_id"],
                "title": existing["paper_title"],
                "chunks": existing["chunk_count"],
                "duplicate": True,
                "message": f"Paper with DOI {doi} already exists.",
            }
    elif doi and force:
        existing = store.find_paper_by_doi(doi)
        if existing:
            logger.info("Force re-ingest: deleting existing paper %s (DOI: %s)", existing["paper_id"], doi)
            store.delete_paper(existing["paper_id"])
            log.delete(doi)

    parsed = parse_pdf(pdf_path)
    if parsed.error:
        warnings.append(f"PDF parsing error: {parsed.error}")
        if not parsed.sections:
            log.record(IngestionRecord(
                doi=doi or "", paper_id="", status="failed",
                chunk_count=0, title=parsed.title, filename=pdf_path.name,
                warnings=warnings, error=parsed.error,
            ))
            return {"paper_id": None, "title": parsed.title, "chunks": 0, "warnings": warnings, "error": parsed.error}

    # Resolve metadata via DOI if available
    paper_meta = {"title": parsed.title, "authors": [], "year": 0, "journal": "", "doi": doi}
    found_doi = doi or parsed.metadata.get("doi")
    if found_doi:
        try:
            crossref_meta = await resolve_doi(found_doi)
            paper_meta.update(crossref_meta)
        except Exception as e:
            logger.warning("Crossref metadata resolution failed for DOI %s: %s", found_doi, e)
            warnings.append(f"Metadata resolution failed for DOI {found_doi}: {e}")

    # Check for duplicate by DOI discovered from the PDF (when original doi param was None)
    effective_doi = paper_meta.get("doi") or found_doi
    if effective_doi and not doi and not force:
        log_entry = log.get_by_doi(effective_doi)
        if log_entry and log_entry["status"] == "success":
            return {
                "paper_id": log_entry["paper_id"],
                "title": log_entry["title"],
                "chunks": log_entry["chunk_count"],
                "duplicate": True,
                "message": f"Paper with DOI {effective_doi} already exists.",
            }
        existing = store.find_paper_by_doi(effective_doi)
        if existing:
            return {
                "paper_id": existing["paper_id"],
                "title": existing["paper_title"],
                "chunks": existing["chunk_count"],
                "duplicate": True,
                "message": f"Paper with DOI {effective_doi} already exists.",
            }

    paper_id = str(uuid.uuid4())
    projects = [project] if project else []
    paper = Paper(
        id=paper_id,
        title=paper_meta["title"],
        authors=paper_meta.get("authors", []),
        year=paper_meta.get("year", 0),
        doi=paper_meta.get("doi"),
        journal=paper_meta.get("journal"),
        filename=pdf_path.name,
        projects=projects,
    )

    # Chunk sections
    chunks = chunk_sections(parsed.sections)
    if not chunks:
        return {"paper_id": paper_id, "title": paper.title, "chunks": 0}

    # Build metadata and store
    texts = [c["text"] for c in chunks]
    metadatas = [
        ChunkMetadata(
            paper_id=paper_id,
            paper_title=paper.title,
            paper_authors=paper.citation_key,
            paper_year=paper.year,
            section_path=c["section_path"],
            chunk_type=c["chunk_type"],
            chunk_index=i,
            projects=json.dumps(projects),
            paper_doi=paper.doi or "",
            paper_journal=paper.journal or "",
        )
        for i, c in enumerate(chunks)
    ]

    store.add_chunks(texts, metadatas)

    paper.chunk_count = len(chunks)

    log.record(IngestionRecord(
        doi=paper.doi or "",
        paper_id=paper_id,
        status="success",
        chunk_count=len(chunks),
        title=paper.title,
        filename=pdf_path.name,
        warnings=warnings,
    ))

    return {
        "paper_id": paper_id,
        "title": paper.title,
        "authors": paper.authors,
        "year": paper.year,
        "doi": paper.doi,
        "journal": paper.journal or "",
        "chunks": len(chunks),
        "warnings": warnings,
    }


@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    project: str | None = Query(None),
    core: bool = Query(False),
    force: bool = Query(False),
):
    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)
    dest = backend.config.settings.raw_dir / file.filename
    content = await file.read()
    dest.write_bytes(content)
    result = await _ingest_pdf(dest, project=project, force=force)

    if result.get("duplicate"):
        # Clean up the uploaded file — paper already exists
        if dest.exists():
            dest.unlink()
    else:
        _route_paper(result, project=project, core=core)
        # Rename PDF to DOI-based filename for consistency
        doi = result.get("doi")
        if doi and dest.exists():
            doi_filename = doi.replace("/", "_") + ".pdf"
            doi_dest = dest.parent / doi_filename
            if doi_dest.exists() and doi_dest != dest:
                doi_dest.unlink()
            if not doi_dest.exists():
                dest.rename(doi_dest)

    return result


@router.post("/doi")
async def add_by_doi(body: dict):
    doi_input = body.get("doi", "")
    project = body.get("project")
    core = body.get("core", False)
    force = body.get("force", False)
    doi = extract_doi(doi_input)
    if not doi:
        return {"error": "Invalid DOI"}

    pdf_path = await fetch_pdf_for_doi(doi)
    if not pdf_path:
        return {"error": "Could not fetch PDF from any open-access source. Please upload manually.", "doi": doi}

    result = await _ingest_pdf(pdf_path, project=project, doi=doi, force=force)
    _route_paper(result, project=project, core=core)
    return result
