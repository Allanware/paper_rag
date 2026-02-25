from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Query, UploadFile

import backend.config
from backend.ingestion.chunker import chunk_sections
from backend.ingestion.dependencies import get_store
from backend.ingestion.metadata import extract_doi, resolve_doi
from backend.ingestion.parser import parse_pdf
from backend.models import ChunkMetadata, Paper

router = APIRouter(prefix="/papers", tags=["papers"])


async def _ingest_pdf(pdf_path: Path, project: str | None = None, doi: str | None = None) -> dict:
    """Shared ingestion logic for PDF upload and DOI add."""
    parsed = parse_pdf(pdf_path)

    # Resolve metadata via DOI if available
    paper_meta = {"title": parsed.title, "authors": [], "year": 0, "journal": "", "doi": doi}
    found_doi = doi or parsed.metadata.get("doi")
    if found_doi:
        try:
            crossref_meta = await resolve_doi(found_doi)
            paper_meta.update(crossref_meta)
        except Exception:
            pass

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
        )
        for i, c in enumerate(chunks)
    ]

    store = get_store()
    store.add_chunks(texts, metadatas)

    paper.chunk_count = len(chunks)

    return {
        "paper_id": paper_id,
        "title": paper.title,
        "authors": paper.authors,
        "year": paper.year,
        "doi": paper.doi,
        "chunks": len(chunks),
    }


@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    project: str | None = Query(None),
):
    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)
    dest = backend.config.settings.raw_dir / file.filename
    content = await file.read()
    dest.write_bytes(content)
    return await _ingest_pdf(dest, project=project)


@router.post("/doi")
async def add_by_doi(body: dict):
    doi_input = body.get("doi", "")
    project = body.get("project")
    doi = extract_doi(doi_input)
    if not doi:
        return {"error": "Invalid DOI"}

    # Try to fetch PDF via Unpaywall
    import httpx
    pdf_path = None
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"https://api.unpaywall.org/v2/{doi}",
                params={"email": backend.config.settings.crossref_email or "test@example.com"},
            )
            if resp.status_code == 200:
                data = resp.json()
                oa_loc = data.get("best_oa_location") or {}
                pdf_url = oa_loc.get("url_for_pdf")
                if pdf_url:
                    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)
                    pdf_resp = await client.get(pdf_url, follow_redirects=True)
                    if pdf_resp.status_code == 200:
                        pdf_path = backend.config.settings.raw_dir / f"{doi.replace('/', '_')}.pdf"
                        pdf_path.write_bytes(pdf_resp.content)
    except Exception:
        pass

    if not pdf_path:
        return {"error": "Could not fetch PDF. Please upload manually.", "doi": doi}

    return await _ingest_pdf(pdf_path, project=project, doi=doi)
