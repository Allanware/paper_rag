from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException

import backend.config
from backend.ingestion.chunker import chunk_sections
from backend.ingestion.metadata import resolve_doi
from backend.ingestion.parser import extract_doi_from_raw_pdf, parse_pdf
from backend.ingestion.pdf_fetcher import fetch_pdf_for_doi
from backend.models import (
    CORE_MARKER,
    ChunkMetadata,
    CoreScope,
    DeleteOutcome,
    DeleteResult,
    DuplicateResult,
    IngestResult,
    IngestionError,
    IngestionOutcome,
    IngestionRecord,
    MovedToCoreResult,
    Paper,
    PaperScope,
    ProjectScope,
    ScopedRemoveResult,
    SharedResult,
)

logger = logging.getLogger(__name__)

MAX_CHUNKS = 5000


@dataclass
class _ForceContext:
    """Metadata for force-reingest cleanup, private to PaperService."""
    old_paper_id: str
    old_log_entry: dict | None
    old_projects: list[str]


def _format_authors(authors_raw) -> str:
    """Format authors for display (matches management/router._format_authors)."""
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


def _unlink_pdf(doi: str) -> None:
    """Delete the cached PDF for a DOI, if it exists."""
    doi_filename = doi.replace("/", "_") + ".pdf"
    pdf_path = backend.config.settings.raw_dir / doi_filename
    if pdf_path.exists():
        pdf_path.unlink()


class PaperService:
    """Centralised paper lifecycle logic.

    Constructor-injected so tests can pass fakes without ``patch()``.
    """

    def __init__(self, store, log, catalog, pm, auth_db):
        self.store = store
        self.log = log
        self.catalog = catalog
        self.pm = pm
        self.auth_db = auth_db
        self._force_ctx: _ForceContext | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def ingest_pdf(
        self,
        pdf_path: Path | None,
        scope: PaperScope,
        *,
        doi: str | None = None,
        force: bool = False,
        on_stage: Callable[[str, str], None] | None = None,
    ) -> IngestionOutcome:
        """Shared ingestion logic for PDF upload and DOI add.

        Flow: resolve DOI -> check duplicate -> fetch PDF (if needed)
        -> resolve Crossref metadata -> parse PDF -> chunk -> store.

        *on_stage(stage, status)* is called at stage transitions when provided.
        """
        warnings: list[str] = []
        _notify = on_stage or (lambda _s, _st: None)

        project = scope.name if isinstance(scope, ProjectScope) else None

        # --- Step 1: Resolve DOI (cheap, before expensive parsing) ---
        _notify("fetch", "in_progress")
        if not doi and pdf_path:
            doi = extract_doi_from_raw_pdf(pdf_path)
            if doi:
                logger.info("Extracted DOI from raw PDF bytes: %s", doi)

        # --- Step 2: DOI required gate ---
        if not doi and pdf_path:
            parsed = await asyncio.to_thread(parse_pdf, pdf_path)
            doi = parsed.metadata.get("doi")
            if not doi:
                _notify("fetch", "failed")
                return IngestionError(
                    paper_id=None,
                    title=parsed.title,
                    error=(
                        "Could not find a DOI in this PDF. "
                        "Please use the DOI input method instead, or ensure the PDF contains a valid DOI."
                    ),
                )
            logger.info("Extracted DOI from parsed PDF text: %s", doi)
        elif not doi:
            _notify("fetch", "failed")
            return IngestionError(
                paper_id=None,
                title="",
                error="No DOI provided and no PDF to extract from.",
            )
        else:
            parsed = None  # defer expensive parsing until after duplicate check

        # --- Step 3: Duplicate check ---
        force_old_paper_id: str | None = None
        force_old_log_entry: dict | None = None
        force_old_projects: list[str] = []

        if not force:
            outcome = self._check_duplicate(doi, scope)
            if outcome is not None:
                for _s in ("fetch", "parse", "embed"):
                    _notify(_s, "done")
                return outcome
        else:
            existing = self.store.find_paper_by_doi(doi)
            if existing:
                force_old_paper_id = existing["paper_id"]
                force_old_log_entry = self.log.get_by_doi(doi)
                force_old_projects = existing.get("projects", [])
                logger.info(
                    "Force re-ingest: will replace paper %s (DOI: %s) after successful re-ingestion",
                    force_old_paper_id, doi,
                )

        # --- Step 3b: Claim DOI to prevent concurrent ingestion ---
        if force_old_paper_id:
            if not self.log.force_claim(doi):
                for _s in ("fetch", "parse", "embed"):
                    _notify(_s, "done")
                return DuplicateResult(
                    paper_id=None,
                    title="",
                    chunks=0,
                    message=f"Paper with DOI {doi} is already being re-ingested by another worker.",
                )
        elif not self.log.try_claim(doi):
            for _s in ("fetch", "parse", "embed"):
                _notify(_s, "done")
            return DuplicateResult(
                paper_id=None,
                title="",
                chunks=0,
                message=f"Paper with DOI {doi} is already being ingested by another worker.",
            )

        # --- Step 3c: Fetch PDF if not already provided (add_by_doi path) ---
        if pdf_path is None:
            pdf_path = await fetch_pdf_for_doi(doi)
            if not pdf_path:
                _notify("fetch", "failed")
                if force_old_paper_id:
                    self.log.force_release(doi)
                else:
                    self.log.record(IngestionRecord(
                        doi=doi, paper_id="", status="failed",
                        chunk_count=0, title="", filename="",
                        warnings=warnings, error="PDF fetch failed",
                    ))
                return IngestionError(
                    paper_id=None,
                    title="",
                    doi=doi,
                    error="Could not fetch PDF from any open-access source. Please upload manually.",
                )

        _notify("fetch", "done")
        # --- Step 4: Resolve metadata via Crossref ---
        _notify("parse", "in_progress")
        paper_meta: dict = {"title": "", "authors": [], "year": 0, "journal": "", "doi": doi}
        try:
            crossref_meta = await resolve_doi(doi)
            paper_meta.update(crossref_meta)
        except Exception as e:
            logger.warning("Crossref metadata resolution failed for DOI %s: %s", doi, e)
            warnings.append(f"Metadata resolution failed for DOI {doi}: {e}")

        # --- Step 5: Parse PDF if not already parsed ---
        if parsed is None:
            parsed = await asyncio.to_thread(parse_pdf, pdf_path)
        if parsed.error:
            warnings.append(f"PDF parsing error: {parsed.error}")
            if not parsed.sections:
                _notify("parse", "failed")
                try:
                    _unlink_pdf(doi)
                except Exception as e:
                    logger.error("PDF cleanup failed for %s: %s", doi, e)
                if force_old_paper_id:
                    self.log.force_release(doi)
                else:
                    self.log.record(IngestionRecord(
                        doi=doi, paper_id="", status="failed",
                        chunk_count=0, title=parsed.title, filename=pdf_path.name,
                        warnings=warnings, error=parsed.error,
                    ))
                return IngestionError(
                    paper_id=None,
                    title=parsed.title,
                    error=parsed.error,
                    warnings=warnings,
                )

        if not paper_meta["title"]:
            paper_meta["title"] = parsed.title

        _notify("parse", "done")
        # --- Step 6: Chunk + store ---
        _notify("embed", "in_progress")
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
            _notify("embed", "failed")
            try:
                _unlink_pdf(doi)
            except Exception as e:
                logger.error("PDF cleanup failed for %s: %s", doi, e)
            if force_old_paper_id:
                self.log.force_release(doi)
            else:
                self.log.record(IngestionRecord(
                    doi=doi, paper_id=paper_id, status="failed",
                    chunk_count=0, title=paper.title, filename=pdf_path.name,
                    warnings=warnings, error="No chunks extracted",
                ))
            return IngestionError(
                paper_id=paper_id,
                title=paper.title,
                warnings=warnings,
            )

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
            await asyncio.to_thread(self.store.add_chunks, texts, metadatas)
        except Exception as e:
            _notify("embed", "failed")
            logger.error("Embedding/storage failed for %s: %s", doi, e)
            try:
                _unlink_pdf(doi)
            except Exception as ue:
                logger.error("PDF cleanup failed for %s: %s", doi, ue)
            if force_old_paper_id:
                self.log.force_release(doi)
            else:
                self.log.record(IngestionRecord(
                    doi=doi, paper_id=paper_id, status="failed",
                    chunk_count=0, title=paper.title, filename=pdf_path.name,
                    warnings=warnings, error=str(e),
                ))
            return IngestionError(
                paper_id=None,
                title=paper.title,
                error="Indexing failed. Please try again.",
                warnings=warnings,
            )

        paper.chunk_count = len(chunks)
        _notify("embed", "done")

        # --- Step 7: Release force lock ---
        if force_old_paper_id:
            self.log.force_release(doi)

        try:
            self.log.record(IngestionRecord(
                doi=doi,
                paper_id=paper_id,
                status="success",
                chunk_count=len(chunks),
                title=paper.title,
                filename=pdf_path.name,
                warnings=warnings,
            ))
        except Exception:
            # Roll back stored chunks so they don't become invisible orphans
            try:
                self.store.delete_paper(paper_id)
            except Exception as rb_err:
                logger.error("Rollback delete_paper(%s) after log failure: %s", paper_id, rb_err)
            raise

        # Store force context for cleanup/rollback after routing
        if force_old_paper_id:
            self._force_ctx = _ForceContext(
                old_paper_id=force_old_paper_id,
                old_log_entry=force_old_log_entry,
                old_projects=force_old_projects,
            )
        else:
            self._force_ctx = None

        return IngestResult(
            paper_id=paper_id,
            title=paper.title,
            authors=paper.authors,
            year=paper.year,
            doi=paper.doi,
            journal=paper.journal or "",
            chunks=len(chunks),
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # Routing — called by the router after ingest_pdf returns
    # ------------------------------------------------------------------

    def route_paper(self, result: IngestionOutcome, *, scope: PaperScope) -> None:
        """Route a successfully ingested paper to the catalog or project papers.

        For SharedResult and MovedToCoreResult, performs the store mutation
        and catalog/project update together.  If the catalog/project update
        fails, the store mutation is rolled back before re-raising.
        """
        project = scope.name if isinstance(scope, ProjectScope) else None
        core = isinstance(scope, CoreScope)

        if isinstance(result, MovedToCoreResult):
            updated = self.store.move_paper_to_core(result.paper_id)
            if updated == 0:
                raise RuntimeError(f"move_paper_to_core updated 0 chunks for {result.paper_id}")
            entry = self._build_catalog_entry_from_outcome(result)
            try:
                if entry:
                    self.catalog.append(entry)
                    self.pm.remove_paper_from_all(result.doi)
            except Exception:
                # Roll back: undo catalog.append if it succeeded
                if entry:
                    try:
                        self.catalog.remove(result.doi)
                    except Exception as rb_err:
                        logger.error("Rollback catalog.remove(%s) failed: %s", result.doi, rb_err)
                # Roll back: restore original project tags
                for proj in result.previous_projects:
                    try:
                        self.store.add_project_to_paper(result.paper_id, proj)
                    except Exception as rb_err:
                        logger.error("Rollback add_project %s failed: %s", proj, rb_err)
                try:
                    self.store.remove_project_from_paper(result.paper_id, CORE_MARKER)
                except Exception as rb_err:
                    logger.error("Rollback remove CORE_MARKER failed: %s", rb_err)
                raise
            return

        if isinstance(result, SharedResult):
            if not project:
                return
            updated = self.store.add_project_to_paper(result.paper_id, project)
            if updated == 0:
                raise RuntimeError(f"add_project_to_paper updated 0 chunks for {result.paper_id}")
            entry = self._build_catalog_entry_from_outcome(result)
            try:
                if entry:
                    self.pm.add_paper(project, entry)
            except Exception:
                # Roll back: remove the project tag we just added
                try:
                    self.store.remove_project_from_paper(result.paper_id, project)
                except Exception as rb_err:
                    logger.error("Rollback remove_project %s failed: %s", project, rb_err)
                raise
            return

        if not isinstance(result, IngestResult):
            return

        entry = self._build_catalog_entry_from_ingest(result)
        if not entry:
            return
        if core:
            self.catalog.append(entry)
        elif project:
            self.pm.add_paper(project, entry)

    def cleanup_force_old_paper(
        self, result: IngestResult, ctx: _ForceContext | None, scope: PaperScope,
    ) -> None:
        """After routing succeeds, clean up the old paper's chunks and metadata.

        Chunks first (irreversible), then metadata.  If chunk deletion
        fails, metadata stays intact and the warning tells the user.
        Metadata removal is scoped: only locations the old paper occupied
        that were NOT overwritten by the new paper's routing are cleaned.
        """
        if not ctx:
            return
        doi = result.doi or ""
        new_project = scope.name if isinstance(scope, ProjectScope) else None
        new_is_core = isinstance(scope, CoreScope)
        try:
            # Chunks first (irreversible) — if this fails, metadata stays intact
            count = self.store.delete_paper(ctx.old_paper_id)
            if count == 0:
                raise RuntimeError(f"delete_paper removed 0 chunks for old paper {ctx.old_paper_id}")
            # Then metadata cleanup (only non-overwritten locations)
            if CORE_MARKER in ctx.old_projects and not new_is_core:
                self.catalog.remove(doi)
            for proj in ctx.old_projects:
                if proj != CORE_MARKER and proj != new_project:
                    self.pm.remove_paper(proj, doi)
            logger.info("Force re-ingest: removed old paper %s (DOI: %s)", ctx.old_paper_id, doi)
        except Exception as e:
            logger.error("Force re-ingest cleanup failed for %s: %s", doi, e)
            result.warnings.append(
                f"Replacement ingested but old paper cleanup failed: {e}"
            )

    def rollback_new_ingest(
        self, result: IngestResult, doi: str | None, route_error: Exception, ctx: _ForceContext | None,
    ) -> IngestionError:
        """Roll back a successful ingest when metadata routing fails."""
        paper_id = result.paper_id
        old_log = ctx.old_log_entry if ctx else None

        if paper_id:
            try:
                self.store.delete_paper(paper_id)
            except Exception as rb_err:
                logger.error("Rollback delete_paper(%s) also failed: %s", paper_id, rb_err)

        if doi and old_log:
            try:
                self.log.record(IngestionRecord(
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
                self.log.delete(doi)
            except Exception as rb_err:
                logger.error("Rollback log.delete(%s) also failed: %s", doi, rb_err)

        return IngestionError(
            paper_id=None,
            title=result.title,
            doi=doi,
            error=f"Metadata routing failed: {route_error}",
            warnings=result.warnings + [f"Metadata routing failed, paper rolled back: {route_error}"],
        )

    # ------------------------------------------------------------------
    # Compound operation — owns the full ingest → route → cleanup flow
    # ------------------------------------------------------------------

    async def ingest_and_route(
        self,
        pdf_path: Path | None,
        scope: PaperScope,
        *,
        doi: str | None = None,
        force: bool = False,
        on_stage: Callable[[str, str], None] | None = None,
    ) -> IngestionOutcome:
        """Ingest a paper and route it to the catalog/project in one call.

        Handles all post-ingest orchestration internally:
        - DuplicateResult / IngestionError → returned immediately.
        - SharedResult / MovedToCoreResult → route metadata (no chunk rollback on failure).
        - IngestResult → route + cleanup old force paper (rollback on failure).
        """
        _notify = on_stage or (lambda _s, _st: None)
        result = await self.ingest_pdf(pdf_path, scope, doi=doi, force=force, on_stage=on_stage)

        if isinstance(result, DuplicateResult):
            _notify("route", "done")
            return result
        if isinstance(result, IngestionError):
            return result

        _notify("route", "in_progress")

        if isinstance(result, (SharedResult, MovedToCoreResult)):
            try:
                self.route_paper(result, scope=scope)
            except Exception as e:
                _notify("route", "failed")
                logger.error("Metadata routing failed for %s: %s", type(result).__name__, e)
                return IngestionError(
                    paper_id=result.paper_id,
                    title=result.title,
                    doi=result.doi,
                    chunks=result.chunks,
                    error=f"Metadata routing failed: {e}",
                    warnings=[f"Metadata routing failed: {e}"],
                )
            _notify("route", "done")
            return result

        # IngestResult — route, then cleanup old paper on force
        assert isinstance(result, IngestResult)
        force_ctx = self._force_ctx
        try:
            self.route_paper(result, scope=scope)
            self.cleanup_force_old_paper(result, force_ctx, scope)
        except Exception as e:
            _notify("route", "failed")
            logger.error("Metadata routing failed for IngestResult: %s — rolling back", e)
            return self.rollback_new_ingest(result, result.doi, e, force_ctx)

        _notify("route", "done")
        return result

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _check_duplicate(self, doi: str, scope: PaperScope) -> IngestionOutcome | None:
        """Check if a paper with this DOI already exists. Returns None to proceed."""
        log_entry = self.log.get_by_doi(doi)
        existing = self.store.find_paper_by_doi(doi)
        project = scope.name if isinstance(scope, ProjectScope) else None

        if log_entry and log_entry["status"] == "success" and existing:
            existing_projects = existing.get("projects", [])
            is_existing_core = CORE_MARKER in existing_projects
            existing_project_names = [p for p in existing_projects if p != CORE_MARKER]

            # Scenario 1: Paper is in core, trying to add to a project → reject
            if is_existing_core and project:
                return DuplicateResult(
                    paper_id=existing["paper_id"],
                    title=existing["paper_title"],
                    chunks=existing["chunk_count"],
                    duplicate_location="core",
                    message=(
                        f'"{existing["paper_title"]}" is already in Core Library, '
                        f"which is shared across all projects."
                    ),
                )

            # Scenario 2: Paper is in project(s), trying to add to core → auto-move
            # Store mutation deferred to route_paper for atomicity.
            if not is_existing_core and existing_project_names and not project:
                project_list = ", ".join(existing_project_names)
                return MovedToCoreResult(
                    paper_id=existing["paper_id"],
                    title=existing["paper_title"],
                    chunks=existing["chunk_count"],
                    doi=existing.get("paper_doi", ""),
                    authors=existing.get("paper_authors", ""),
                    year=existing.get("paper_year", 0),
                    journal=existing.get("paper_journal", ""),
                    previous_projects=existing_project_names,
                    message=(
                        f'"{existing["paper_title"]}" was in project(s): {project_list}. '
                        f"It has been moved to Core Library and is now shared across all projects."
                    ),
                )

            # Scenario 3: Paper is in project Y, trying to add to project X → share
            # Store mutation deferred to route_paper for atomicity.
            if project and project not in existing_projects:
                return SharedResult(
                    paper_id=existing["paper_id"],
                    title=existing["paper_title"],
                    chunks=existing["chunk_count"],
                    doi=existing.get("paper_doi", ""),
                    authors=existing.get("paper_authors", ""),
                    year=existing.get("paper_year", 0),
                    journal=existing.get("paper_journal", ""),
                    message=(
                        f'"{existing["paper_title"]}" was already ingested. '
                        f"It is now also shared with project {project}."
                    ),
                )

            # Same-location duplicate
            return DuplicateResult(
                paper_id=existing["paper_id"],
                title=existing["paper_title"],
                chunks=existing["chunk_count"],
                duplicate_location="core" if is_existing_core else "project",
                duplicate_projects=existing_project_names,
                message=f'"{existing["paper_title"]}" is already in the library.',
            )

        elif log_entry and log_entry["status"] == "success":
            # In ingestion log but not in ChromaDB (inconsistent state)
            return DuplicateResult(
                paper_id=log_entry["paper_id"],
                title=log_entry["title"],
                chunks=log_entry["chunk_count"],
                message=f"Paper with DOI {doi} already exists.",
            )

        elif existing and not log_entry:
            # Chunks in store but no log entry — orphaned from a prior
            # ingest whose success-log write failed.  Block re-ingestion
            # to prevent duplicate chunks.
            return DuplicateResult(
                paper_id=existing["paper_id"],
                title=existing.get("paper_title", ""),
                chunks=existing.get("chunk_count", 0),
                message=(
                    f"Paper with DOI {doi} has stored chunks from a previous "
                    f"incomplete ingestion. Remove it first or use force=true."
                ),
            )

        return None

    def _build_catalog_entry_from_ingest(self, result: IngestResult) -> dict | None:
        """Build a catalog/project entry from a fresh IngestResult."""
        if not result.doi or result.chunks == 0:
            return None
        return {
            "doi": result.doi,
            "title": result.title,
            "year": result.year,
            "journal": result.journal,
            "authors": result.authors,
            "source": "manual",
        }

    def _build_catalog_entry_from_outcome(self, result: SharedResult | MovedToCoreResult) -> dict | None:
        """Build a catalog/project entry from a shared/moved outcome."""
        doi = result.doi
        if not doi or result.chunks == 0:
            return None
        return {
            "doi": doi,
            "title": result.title,
            "year": result.year,
            "journal": result.journal,
            "authors": result.authors,
            "source": "manual",
        }

    # ------------------------------------------------------------------
    # Paper listing (from management/router.py)
    # ------------------------------------------------------------------

    def list_papers(
        self,
        project: str | None = None,
        scope: str | None = None,
    ) -> list[dict]:
        """Build the paper list for the library endpoint.

        scope=core: only core catalog papers.
        project=X: core papers + project X papers.
        Neither (all): core papers + all project papers.
        Only papers with a successful ingestion log entry are returned.
        """
        catalog_papers = self.catalog.list_all()

        metadata_by_doi: dict[str, dict] = {}
        core_dois: set[str] = set()
        for p in catalog_papers:
            doi = (p.get("doi") or "").lower().strip()
            if doi:
                metadata_by_doi[doi] = p
                core_dois.add(doi)

        paper_group: dict[str, str] = {doi: "Core Library" for doi in core_dois}

        if scope == "core":
            candidate_dois = set(core_dois)
        elif project:
            candidate_dois = set(core_dois)
            for p in self.pm.get_papers(project):
                doi = (p.get("doi") or "").lower().strip()
                if doi:
                    candidate_dois.add(doi)
                    if doi not in core_dois:
                        paper_group[doi] = project
                        if doi not in metadata_by_doi:
                            metadata_by_doi[doi] = p
        else:
            candidate_dois = set(core_dois)
            for proj in self.pm.list_all():
                for p in self.pm.get_papers(proj["name"]):
                    doi = (p.get("doi") or "").lower().strip()
                    if doi:
                        candidate_dois.add(doi)
                        if doi not in core_dois:
                            paper_group[doi] = proj["name"]
                            if doi not in metadata_by_doi:
                                metadata_by_doi[doi] = p

        all_records = self.log.all_records()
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

    # ------------------------------------------------------------------
    # Project paper cleanup (from management/router.py)
    # ------------------------------------------------------------------

    def cleanup_project_papers(self, name: str, *, paper_dois: list[str] | None = None) -> int:
        """Remove store/log/PDF artifacts for papers belonging to a project.

        For papers exclusive to this project, performs a full delete (Chroma, BM25,
        ingestion log, raw PDF).  For shared papers, just removes the project tag.
        Returns the number of papers fully deleted.

        If *paper_dois* is provided, uses that list instead of reading from the
        project_papers table (useful when metadata has already been deleted).
        """
        if paper_dois is None:
            paper_dois = self.pm.get_paper_dois(name)
        project_dois = paper_dois
        deleted_papers = 0
        for doi in project_dois:
            existing = self.store.find_paper_by_doi(doi)
            if not existing:
                continue
            p = existing
            projects = p.get("projects", [])
            if projects == [name]:
                # Chunks first (irreversible), then metadata cleanup.
                # If chunk deletion fails, metadata stays intact.
                count = self.store.delete_paper(p["paper_id"])
                if count == 0:
                    raise RuntimeError(f"delete_paper removed 0 chunks for {p['paper_id']}")
                pdoi = p.get("paper_doi", "")
                if pdoi:
                    self.log.delete(pdoi)
                    _unlink_pdf(pdoi)
                deleted_papers += 1
            else:
                removed = self.store.remove_project_from_paper(p["paper_id"], name)
                if removed == 0:
                    raise RuntimeError(f"remove_project_from_paper updated 0 chunks for {p['paper_id']}")
        return deleted_papers

    # ------------------------------------------------------------------
    # Paper deletion (from management/router.py)
    # ------------------------------------------------------------------

    def delete_paper(self, paper_id: str, *, project: str | None = None, user: dict) -> DeleteOutcome:
        """Delete or scope-remove a paper.

        Raises HTTPException for auth/not-found errors.
        """
        papers = self.store.list_papers()
        paper_doi = None
        for p in papers:
            if p["paper_id"] == paper_id:
                paper_doi = p.get("paper_doi", "")
                break

        if paper_doi is None:
            raise HTTPException(status_code=404, detail="Paper not found")

        existing = self.store.find_paper_by_doi(paper_doi) if paper_doi else None
        paper_projects = existing.get("projects", []) if existing else []
        is_core = CORE_MARKER in paper_projects
        non_core_projects = [pp for pp in paper_projects if pp != CORE_MARKER]
        locations = (["Core Library"] if is_core else []) + non_core_projects
        is_shared = len(locations) > 1

        # Auth + scope checks
        self._authorize_delete(paper_projects, project, user, is_shared, non_core_projects, locations)

        # Scoped removal: remove paper from a specific project only (when truly shared)
        # Metadata first (pm.remove_paper), then store tag.  If the store
        # update fails, roll back the metadata removal so both stay consistent.
        if project and is_shared:
            if project not in non_core_projects:
                raise HTTPException(status_code=404, detail=f"Paper not found in project '{project}'")
            # Snapshot the entry for rollback before removing
            project_papers = self.pm.get_papers(project)
            old_entry = next(
                (p for p in project_papers if (p.get("doi") or "").lower().strip() == paper_doi.lower().strip()),
                None,
            )
            self.pm.remove_paper(project, paper_doi)
            try:
                removed = self.store.remove_project_from_paper(paper_id, project)
                if removed == 0:
                    raise RuntimeError(f"remove_project_from_paper updated 0 chunks for {paper_id}")
            except Exception:
                # Roll back: re-add the project metadata entry
                if old_entry:
                    try:
                        self.pm.add_paper(project, old_entry)
                    except Exception as rb_err:
                        logger.error("Rollback pm.add_paper(%s) failed: %s", project, rb_err)
                raise
            return ScopedRemoveResult(paper_id=paper_id, removed_from=project)

        # Single-location paper: full delete
        if project:
            if project not in non_core_projects:
                raise HTTPException(status_code=404, detail=f"Paper not found in project '{project}'")

        # Delete chunks first (irreversible), then clean up metadata.
        # If chunk deletion fails, metadata stays intact and the paper
        # remains fully searchable.
        count = self.store.delete_paper(paper_id)
        if count == 0:
            raise RuntimeError(f"delete_paper removed 0 chunks for {paper_id}")

        cleanup_warnings: list[str] = []
        if paper_doi:
            for label, fn in [
                ("ingestion log", lambda: self.log.delete(paper_doi)),
                ("catalog", lambda: self.catalog.remove(paper_doi)),
                ("project metadata", lambda: self.pm.remove_paper_from_all(paper_doi)),
                ("PDF file", lambda: _unlink_pdf(paper_doi)),
            ]:
                try:
                    fn()
                except Exception as e:
                    logger.error("Paper delete: %s cleanup failed for %s: %s", label, paper_doi, e)
                    cleanup_warnings.append(f"{label} cleanup failed ({e})")

        return DeleteResult(paper_id=paper_id, deleted_chunks=count, warnings=cleanup_warnings)

    # ------------------------------------------------------------------
    # Authorization (centralized)
    # ------------------------------------------------------------------

    def resolve_and_authorize(
        self,
        *,
        project: str | None,
        core: bool,
        force: bool,
        user: dict,
    ) -> PaperScope:
        """Resolve HTTP params to a PaperScope and enforce auth.

        Order: reject contradictions → force auth → core auth →
        admin-default → project exists (404) → membership (403).
        Raises HTTPException on failure.
        """
        if core and project:
            raise HTTPException(status_code=400, detail="Cannot specify both core=true and project")
        if force and not user.get("is_admin"):
            raise HTTPException(status_code=403, detail="Only admin can force re-ingest")
        if core and not user.get("is_admin"):
            raise HTTPException(status_code=403, detail="Only admin can add to core library")
        if not core and not project and not user.get("is_admin"):
            raise HTTPException(status_code=400, detail="Specify a project or use core=true (admin only)")
        if not core and not project and user.get("is_admin"):
            return CoreScope()

        if project:
            if self.pm.get(project) is None:
                raise HTTPException(status_code=404, detail=f"Project '{project}' does not exist")
            if not user.get("is_admin") and not self.auth_db.is_project_member(project, user["sub"]):
                raise HTTPException(status_code=403, detail="Not a member of this project")
            return ProjectScope(project)

        return CoreScope()

    def _authorize_delete(
        self,
        paper_projects: list[str],
        project_param: str | None,
        user: dict,
        is_shared: bool,
        non_core_projects: list[str],
        locations: list[str],
    ) -> None:
        """Auth for paper deletion."""
        is_core = CORE_MARKER in paper_projects

        # Shared paper without explicit project scope → 409
        if is_shared and not project_param:
            raise HTTPException(
                status_code=409,
                detail=f"Paper exists in multiple locations: {locations}. Specify ?project= to remove from one.",
            )

        # Scoped removal auth
        if project_param and is_shared:
            if not user.get("is_admin") and not self.auth_db.is_project_member(project_param, user["sub"]):
                raise HTTPException(status_code=403, detail="Not a member of this project")
            return

        # Single-location auth
        if project_param:
            if not user.get("is_admin") and not self.auth_db.is_project_member(project_param, user["sub"]):
                raise HTTPException(status_code=403, detail="Not a member of this project")
        elif not user.get("is_admin"):
            if is_core:
                raise HTTPException(status_code=403, detail="Only admin can delete core papers")
            authorized = any(self.auth_db.is_project_member(proj_name, user["sub"]) for proj_name in non_core_projects)
            if not authorized:
                raise HTTPException(status_code=403, detail="Not authorized to delete this paper")
