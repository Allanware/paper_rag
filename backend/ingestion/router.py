from __future__ import annotations

import logging
import uuid
from pathlib import Path

import bibtexparser
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

import backend.config
from backend.auth.dependencies import get_current_user
from backend.ingestion.chunker import chunk_sections
from backend.ingestion.dependencies import get_auth_db, get_catalog, get_ingestion_log, get_project_manager, get_store
from backend.ingestion.metadata import extract_doi, resolve_doi
from backend.ingestion.parser import extract_doi_from_raw_pdf, parse_pdf
from backend.ingestion.pdf_fetcher import fetch_pdf_for_doi
from backend.models import CORE_MARKER, ChunkMetadata, IngestionRecord, Paper

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["papers"])

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_CHUNKS = 5000  # Cap chunk count to bound memory for embeddings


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

    Handles three cases:
    - Normal ingestion: route to core catalog or project papers.json.
    - ``shared=True``: paper shared to new project (metadata already updated in store).
    - ``moved_to_core=True``: paper moved from project(s) to core (metadata already updated).
    """
    if result.get("moved_to_core"):
        # Scenario 2: metadata already updated in store; update JSON files.
        # Add to catalog first — if that fails, the paper stays in its
        # original project(s) instead of vanishing from both.
        entry = _build_project_paper(result)
        if entry:
            get_catalog().append(entry)
            pm = get_project_manager()
            pm.remove_paper_from_all(result.get("doi", ""))
        return

    if result.get("shared"):
        # Scenario 3: metadata already updated in store; add to project papers.json
        entry = _build_project_paper(result)
        if entry and project:
            get_project_manager().add_paper(project, entry)
        return

    entry = _build_project_paper(result)
    if not entry:
        return
    if core:
        get_catalog().append(entry)
    elif project:
        get_project_manager().add_paper(project, entry)


def _cleanup_force_old_paper(result: dict) -> None:
    """After routing succeeds, delete the old paper that was force-replaced."""
    old_id = result.pop("_force_old_paper_id", None)
    old_log = result.pop("_force_old_log_entry", None)
    if not old_id:
        return
    doi = result.get("doi", "")
    store = get_store()
    try:
        store.delete_paper(old_id)
        get_catalog().remove(doi)
        get_project_manager().remove_paper_from_all(doi)
        logger.info("Force re-ingest: removed old paper %s (DOI: %s)", old_id, doi)
    except Exception as e:
        logger.error("Force re-ingest cleanup failed for %s: %s", doi, e)
        result.setdefault("warnings", []).append(
            f"Replacement ingested but old paper cleanup failed: {e}"
        )


def _rollback_ingest(result: dict, doi: str | None, route_error: Exception) -> None:
    """Roll back a successful ingest when metadata routing fails.

    Deletes the newly stored chunks.  For force re-ingest, restores the
    old paper's log record; otherwise deletes the log entry.
    """
    paper_id = result.get("paper_id")
    old_log = result.pop("_force_old_log_entry", None)
    result.pop("_force_old_paper_id", None)
    store = get_store()
    log = get_ingestion_log()
    if paper_id:
        try:
            store.delete_paper(paper_id)
        except Exception as rb_err:
            logger.error("Rollback delete_paper(%s) also failed: %s", paper_id, rb_err)
    if doi and old_log:
        # Force re-ingest: restore the old paper's success record
        try:
            log.record(IngestionRecord(
                doi=doi,
                paper_id=old_log["paper_id"],
                status=old_log["status"],
                chunk_count=old_log.get("chunk_count", 0),
                title=old_log.get("title", ""),
                filename=old_log.get("filename", ""),
            ))
        except Exception as rb_err:
            logger.error("Rollback log restore for %s failed: %s", doi, rb_err)
    elif doi:
        try:
            log.delete(doi)
        except Exception as rb_err:
            logger.error("Rollback log.delete(%s) also failed: %s", doi, rb_err)
    result["paper_id"] = None
    result["chunks"] = 0
    result["error"] = f"Metadata routing failed: {route_error}"
    result.setdefault("warnings", []).append(f"Metadata routing failed, paper rolled back: {route_error}")


async def _ingest_pdf(
    pdf_path: Path | None, project: str | None = None, doi: str | None = None, force: bool = False,
) -> dict:
    """Shared ingestion logic for PDF upload and DOI add.

    Flow: resolve DOI → check duplicate → fetch PDF (if needed) → resolve Crossref metadata → parse PDF → chunk → store.
    DOI resolution and duplicate checks happen BEFORE expensive PDF fetch/parsing.

    ``pdf_path`` may be None when called from ``add_by_doi``; the PDF is
    fetched after the duplicate check so that existing/shared/moved papers
    never trigger a fetch at all.
    """
    warnings: list[str] = []
    log = get_ingestion_log()
    store = get_store()

    # --- Step 1: Resolve DOI (cheap, before expensive parsing) ---
    if not doi and pdf_path:
        doi = extract_doi_from_raw_pdf(pdf_path)
        if doi:
            logger.info("Extracted DOI from raw PDF bytes: %s", doi)

    # --- Step 2: DOI required gate ---
    # If still no DOI, parse the full PDF as last resort
    if not doi and pdf_path:
        parsed = parse_pdf(pdf_path)
        doi = parsed.metadata.get("doi")
        if not doi:
            error_msg = (
                "Could not find a DOI in this PDF. "
                "Please use the DOI input method instead, or ensure the PDF contains a valid DOI."
            )
            return {"paper_id": None, "title": parsed.title, "chunks": 0, "error": error_msg}
        logger.info("Extracted DOI from parsed PDF text: %s", doi)
    elif not doi:
        return {"paper_id": None, "title": "", "chunks": 0, "error": "No DOI provided and no PDF to extract from."}
    else:
        parsed = None  # defer expensive parsing until after duplicate check

    # --- Step 3: Duplicate check (before expensive parsing/Crossref) ---
    # If force re-ingest, we remember the old paper_id and log entry but
    # defer deletion until after routing succeeds.  If ingestion or routing
    # fails, the old paper stays intact.
    force_old_paper_id: str | None = None
    force_old_log_entry: dict | None = None

    if not force:
        log_entry = log.get_by_doi(doi)
        existing = store.find_paper_by_doi(doi)

        if log_entry and log_entry["status"] == "success" and existing:
            existing_projects = existing.get("projects", [])
            is_existing_core = CORE_MARKER in existing_projects
            existing_project_names = [p for p in existing_projects if p != CORE_MARKER]
            target_project = project  # None means targeting core

            # Scenario 1: Paper is in core, trying to add to a project
            # → reject: already accessible from all projects
            if is_existing_core and target_project:
                return {
                    "paper_id": existing["paper_id"],
                    "title": existing["paper_title"],
                    "chunks": existing["chunk_count"],
                    "duplicate": True,
                    "duplicate_location": "core",
                    "message": (
                        f'"{existing["paper_title"]}" is already in Core Library, '
                        f"which is shared across all projects."
                    ),
                }

            # Scenario 2: Paper is in project(s), trying to add to core
            # → auto-move: update metadata + JSON files
            if not is_existing_core and existing_project_names and not target_project:
                updated = store.move_paper_to_core(existing["paper_id"])
                project_list = ", ".join(existing_project_names)
                logger.info(
                    "Moved paper %s from projects [%s] to core (%d chunks updated)",
                    existing["paper_id"], project_list, updated,
                )
                return {
                    "paper_id": existing["paper_id"],
                    "title": existing["paper_title"],
                    "chunks": existing["chunk_count"],
                    "doi": existing.get("paper_doi", ""),
                    "authors": existing.get("paper_authors", ""),
                    "year": existing.get("paper_year", 0),
                    "journal": existing.get("paper_journal", ""),
                    "moved_to_core": True,
                    "previous_projects": existing_project_names,
                    "message": (
                        f'"{existing["paper_title"]}" was in project(s): {project_list}. '
                        f"It has been moved to Core Library and is now shared across all projects."
                    ),
                }

            # Scenario 3: Paper is in project Y, trying to add to project X
            # → share: update chunk metadata, no re-ingestion
            if target_project and target_project not in existing_projects:
                updated = store.add_project_to_paper(existing["paper_id"], target_project)
                logger.info(
                    "Shared paper %s with project %s (%d chunks updated)",
                    existing["paper_id"], target_project, updated,
                )
                return {
                    "paper_id": existing["paper_id"],
                    "title": existing["paper_title"],
                    "chunks": existing["chunk_count"],
                    "doi": existing.get("paper_doi", ""),
                    "authors": existing.get("paper_authors", ""),
                    "year": existing.get("paper_year", 0),
                    "journal": existing.get("paper_journal", ""),
                    "shared": True,
                    "message": (
                        f'"{existing["paper_title"]}" was already ingested. '
                        f"It is now also shared with project {target_project}."
                    ),
                }

            # Same-location duplicate (paper already in this exact target)
            return {
                "paper_id": existing["paper_id"],
                "title": existing["paper_title"],
                "chunks": existing["chunk_count"],
                "duplicate": True,
                "duplicate_location": "core" if is_existing_core else "project",
                "duplicate_projects": existing_project_names,
                "message": f'"{existing["paper_title"]}" is already in the library.',
            }

        elif log_entry and log_entry["status"] == "success":
            # In ingestion log but not in ChromaDB (inconsistent state)
            return {
                "paper_id": log_entry["paper_id"],
                "title": log_entry["title"],
                "chunks": log_entry["chunk_count"],
                "duplicate": True,
                "message": f"Paper with DOI {doi} already exists.",
            }
    else:
        existing = store.find_paper_by_doi(doi)
        if existing:
            force_old_paper_id = existing["paper_id"]
            force_old_log_entry = log.get_by_doi(doi)
            logger.info("Force re-ingest: will replace paper %s (DOI: %s) after successful re-ingestion", force_old_paper_id, doi)
            # Don't touch the log — the old success record stays visible
            # so the paper remains in _build_paper_list() throughout.
            # If ingestion fails, nothing changes.  If it succeeds,
            # log.record(success) atomically overwrites the old entry.

    # --- Step 3b: Claim DOI to prevent concurrent ingestion ---
    # Two workers can both pass the duplicate check above; this atomic claim
    # ensures only one proceeds.  The loser gets a duplicate response before
    # any expensive work (Crossref, parsing, embedding) begins.
    if force_old_paper_id:
        # Force re-ingest: use a separate lock table so the old success
        # record stays untouched and the paper remains visible.
        if not log.force_claim(doi):
            return {
                "paper_id": None,
                "title": "",
                "chunks": 0,
                "duplicate": True,
                "message": f"Paper with DOI {doi} is already being re-ingested by another worker.",
            }
    elif not log.try_claim(doi):
        return {
            "paper_id": None,
            "title": "",
            "chunks": 0,
            "duplicate": True,
            "message": f"Paper with DOI {doi} is already being ingested by another worker.",
        }

    # --- Step 3c: Fetch PDF if not already provided (add_by_doi path) ---
    # Deferred until after duplicate/share/move checks so that existing
    # papers never trigger a fetch.
    if pdf_path is None:
        pdf_path = await fetch_pdf_for_doi(doi)
        if not pdf_path:
            if force_old_paper_id:
                log.force_release(doi)
            else:
                log.record(IngestionRecord(
                    doi=doi, paper_id="", status="failed",
                    chunk_count=0, title="", filename="",
                    warnings=warnings, error="PDF fetch failed",
                ))
            return {"error": "Could not fetch PDF from any open-access source. Please upload manually.", "doi": doi}

    # --- Step 4: Resolve metadata via Crossref ---
    paper_meta: dict = {"title": "", "authors": [], "year": 0, "journal": "", "doi": doi}
    try:
        crossref_meta = await resolve_doi(doi)
        paper_meta.update(crossref_meta)
    except Exception as e:
        logger.warning("Crossref metadata resolution failed for DOI %s: %s", doi, e)
        warnings.append(f"Metadata resolution failed for DOI {doi}: {e}")

    # --- Step 5: Parse PDF if not already parsed ---
    if parsed is None:
        parsed = parse_pdf(pdf_path)
    if parsed.error:
        warnings.append(f"PDF parsing error: {parsed.error}")
        if not parsed.sections:
            if force_old_paper_id:
                log.force_release(doi)
            else:
                log.record(IngestionRecord(
                    doi=doi, paper_id="", status="failed",
                    chunk_count=0, title=parsed.title, filename=pdf_path.name,
                    warnings=warnings, error=parsed.error,
                ))
            return {"paper_id": None, "title": parsed.title, "chunks": 0, "warnings": warnings, "error": parsed.error}

    # Use Crossref title if available, fall back to parsed title
    if not paper_meta["title"]:
        paper_meta["title"] = parsed.title

    # --- Step 6: Chunk + store ---
    paper_id = str(uuid.uuid4())
    projects = [project] if project else [CORE_MARKER]
    paper = Paper(
        id=paper_id,
        title=paper_meta["title"],
        authors=paper_meta.get("authors", []),
        year=paper_meta.get("year", 0),
        doi=doi,
        journal=paper_meta.get("journal"),
        filename=pdf_path.name,
        projects=projects,
    )

    chunks = chunk_sections(parsed.sections)
    if len(chunks) > MAX_CHUNKS:
        warnings.append(f"Document produced {len(chunks)} chunks, truncated to {MAX_CHUNKS}")
        logger.warning("Truncating %d chunks to %d for DOI %s", len(chunks), MAX_CHUNKS, doi)
        chunks = chunks[:MAX_CHUNKS]
    if not chunks:
        if force_old_paper_id:
            log.force_release(doi)
        else:
            log.record(IngestionRecord(
                doi=doi, paper_id=paper_id, status="failed",
                chunk_count=0, title=paper.title, filename=pdf_path.name,
                warnings=warnings, error="No chunks extracted",
            ))
        return {"paper_id": paper_id, "title": paper.title, "chunks": 0, "warnings": warnings}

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
            projects=projects,
            paper_doi=paper.doi or "",
            paper_journal=paper.journal or "",
        )
        for i, c in enumerate(chunks)
    ]

    try:
        store.add_chunks(texts, metadatas)
    except Exception as e:
        logger.error("Embedding/storage failed for %s: %s", doi, e)
        if force_old_paper_id:
            log.force_release(doi)
        else:
            log.record(IngestionRecord(
                doi=doi, paper_id=paper_id, status="failed",
                chunk_count=0, title=paper.title, filename=pdf_path.name,
                warnings=warnings, error=str(e),
            ))
        return {"paper_id": None, "title": paper.title, "chunks": 0, "error": "Indexing failed. Please try again.", "warnings": warnings}

    paper.chunk_count = len(chunks)

    # --- Step 7: Release force lock.  Old paper cleanup is deferred to the
    # caller so it can happen after metadata routing succeeds — if routing
    # fails, the old paper stays intact instead of being lost. ---
    if force_old_paper_id:
        log.force_release(doi)

    log.record(IngestionRecord(
        doi=doi,
        paper_id=paper_id,
        status="success",
        chunk_count=len(chunks),
        title=paper.title,
        filename=pdf_path.name,
        warnings=warnings,
    ))

    result = {
        "paper_id": paper_id,
        "title": paper.title,
        "authors": paper.authors,
        "year": paper.year,
        "doi": paper.doi,
        "journal": paper.journal or "",
        "chunks": len(chunks),
        "warnings": warnings,
    }
    if force_old_paper_id:
        result["_force_old_paper_id"] = force_old_paper_id
        result["_force_old_log_entry"] = force_old_log_entry
    return result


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
    if core and project:
        raise HTTPException(status_code=400, detail="Cannot specify both core=true and project")
    db = get_auth_db()
    if force and not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Only admin can force re-ingest")
    if core and not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Only admin can add to core library")
    if not core and not project and not user.get("is_admin"):
        raise HTTPException(status_code=400, detail="Specify a project or use core=true (admin only)")
    # Admin with neither flag defaults to core (chunks get CORE_MARKER)
    if not core and not project and user.get("is_admin"):
        core = True
    if project and get_project_manager().get(project) is None:
        raise HTTPException(status_code=404, detail=f"Project '{project}' does not exist")
    if project and not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
        raise HTTPException(status_code=403, detail="Not a member of this project")
    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)
    # Use a UUID temp name so concurrent uploads with the same filename
    # don't overwrite each other's bytes.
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
    result = await _ingest_pdf(dest, project=project, force=force)

    if result.get("duplicate") or result.get("error"):
        # Clean up the uploaded file — paper already exists or ingestion failed
        if dest.exists():
            dest.unlink()
    elif result.get("shared") or result.get("moved_to_core"):
        # Metadata-only update — no new chunks were created, so never roll back
        try:
            _route_paper(result, project=project, core=core)
        except Exception as e:
            logger.error("Metadata routing failed for upload: %s", e)
            result["error"] = f"Metadata routing failed: {e}"
            result.setdefault("warnings", []).append(f"Metadata routing failed: {e}")
        if dest.exists():
            dest.unlink()
    else:
        try:
            _route_paper(result, project=project, core=core)
            _cleanup_force_old_paper(result)
        except Exception as e:
            logger.error("Metadata routing failed for upload: %s — rolling back", e)
            _rollback_ingest(result, result.get("doi"), e)
            # Clean up the uploaded file on rollback
            if dest.exists():
                dest.unlink()
        else:
            # Rename PDF to DOI-based filename for consistency
            doi = result.get("doi")
            if doi and dest.exists():
                doi_filename = doi.replace("/", "_") + ".pdf"
                doi_dest = dest.parent / doi_filename
                if doi_dest.exists() and doi_dest != dest:
                    doi_dest.unlink()
                if not doi_dest.exists():
                    dest.rename(doi_dest)

    result.pop("_force_old_paper_id", None)
    result.pop("_force_old_log_entry", None)
    return result


@router.post("/doi")
async def add_by_doi(body: dict, user: dict = Depends(get_current_user)):
    doi_input = body.get("doi", "")
    project = body.get("project")
    core = body.get("core", False)
    force = body.get("force", False)
    if core and project:
        raise HTTPException(status_code=400, detail="Cannot specify both core=true and project")
    db = get_auth_db()
    if force and not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Only admin can force re-ingest")
    if core and not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Only admin can add to core library")
    if not core and not project and not user.get("is_admin"):
        raise HTTPException(status_code=400, detail="Specify a project or use core=true (admin only)")
    if not core and not project and user.get("is_admin"):
        core = True
    if project and get_project_manager().get(project) is None:
        raise HTTPException(status_code=404, detail=f"Project '{project}' does not exist")
    if project and not user.get("is_admin") and not db.is_project_member(project, user["sub"]):
        raise HTTPException(status_code=403, detail="Not a member of this project")
    doi = extract_doi(doi_input)
    if not doi:
        raise HTTPException(status_code=400, detail="Invalid DOI")

    result = await _ingest_pdf(None, project=project, doi=doi, force=force)
    if result.get("shared") or result.get("moved_to_core"):
        # Metadata-only update — no new chunks were created, so never roll back
        try:
            _route_paper(result, project=project, core=core)
        except Exception as e:
            logger.error("Metadata routing failed for DOI %s: %s", doi, e)
            result["error"] = f"Metadata routing failed: {e}"
            result.setdefault("warnings", []).append(f"Metadata routing failed: {e}")
    elif not result.get("duplicate") and not result.get("error"):
        try:
            _route_paper(result, project=project, core=core)
            _cleanup_force_old_paper(result)
        except Exception as e:
            logger.error("Metadata routing failed for DOI %s: %s — rolling back", doi, e)
            _rollback_ingest(result, doi, e)
    result.pop("_force_old_paper_id", None)
    result.pop("_force_old_log_entry", None)
    return result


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
