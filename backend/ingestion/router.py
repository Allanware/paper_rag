from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path

import httpx
from fastapi import APIRouter, File, Query, UploadFile

import backend.config
from backend.ingestion.chunker import chunk_sections
from backend.ingestion.dependencies import get_store
from backend.ingestion.metadata import extract_doi, resolve_doi
from backend.ingestion.parser import parse_pdf
from backend.models import ChunkMetadata, Paper

logger = logging.getLogger(__name__)

MIN_PDF_SIZE = 50_000  # 50 KB minimum for a valid PDF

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


def _is_valid_pdf_bytes(content: bytes) -> bool:
    """Check that downloaded content looks like a real PDF."""
    return len(content) >= MIN_PDF_SIZE and content[:5] == b"%PDF-"


async def _try_unpaywall(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try Unpaywall API for open-access PDF URL."""
    email = backend.config.settings.crossref_email or "skalalab@wisc.edu"
    try:
        resp = await client.get(
            f"https://api.unpaywall.org/v2/{doi}",
            params={"email": email},
        )
        if resp.status_code != 200:
            logger.info("Unpaywall returned %d for %s", resp.status_code, doi)
            return None
        data = resp.json()
        # Check best_oa_location first, then iterate all locations
        best = data.get("best_oa_location") or {}
        if best.get("url_for_pdf"):
            return best["url_for_pdf"]
        for loc in data.get("oa_locations", []):
            if loc.get("url_for_pdf"):
                return loc["url_for_pdf"]
    except Exception as e:
        logger.warning("Unpaywall error for %s: %s", doi, e)
    return None


async def _try_semantic_scholar(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try Semantic Scholar API for open-access PDF URL."""
    try:
        resp = await client.get(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}",
            params={"fields": "openAccessPdf,isOpenAccess"},
        )
        if resp.status_code == 200:
            oa = resp.json().get("openAccessPdf")
            if oa and oa.get("url"):
                return oa["url"]
    except Exception as e:
        logger.warning("Semantic Scholar error for %s: %s", doi, e)
    return None


async def _try_openalex(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try OpenAlex API for open-access PDF URL."""
    try:
        resp = await client.get(
            f"https://api.openalex.org/works/doi:{doi}",
            headers={"User-Agent": "SkalaLabVault/1.0 (mailto:skalalab@wisc.edu)"},
        )
        if resp.status_code == 200:
            data = resp.json()
            best = data.get("best_oa_location") or {}
            if best.get("pdf_url"):
                return best["pdf_url"]
            for loc in data.get("locations", []):
                if loc.get("pdf_url"):
                    return loc["pdf_url"]
    except Exception as e:
        logger.warning("OpenAlex error for %s: %s", doi, e)
    return None


async def _try_europepmc(doi: str, client: httpx.AsyncClient) -> str | None:
    """Try Europe PMC for open-access PDF URL."""
    try:
        resp = await client.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": f"DOI:{doi}", "format": "json", "resultType": "core"},
        )
        if resp.status_code == 200:
            results = resp.json().get("resultList", {}).get("result", [])
            for r in results:
                pmcid = r.get("pmcid")
                if pmcid:
                    return f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf"
    except Exception as e:
        logger.warning("Europe PMC error for %s: %s", doi, e)
    return None


async def _fetch_pdf_for_doi(doi: str) -> Path | None:
    """Try multiple OA sources to download a PDF for a DOI."""
    dest = backend.config.settings.raw_dir / f"{doi.replace('/', '_')}.pdf"
    if dest.exists() and _is_valid_pdf_bytes(dest.read_bytes()):
        logger.info("PDF already cached: %s", dest.name)
        return dest

    backend.config.settings.raw_dir.mkdir(parents=True, exist_ok=True)

    sources = [
        ("Unpaywall", _try_unpaywall),
        ("Semantic Scholar", _try_semantic_scholar),
        ("OpenAlex", _try_openalex),
        ("Europe PMC", _try_europepmc),
    ]

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for source_name, source_fn in sources:
            pdf_url = await source_fn(doi, client)
            if not pdf_url:
                logger.info("%s: no PDF URL for %s", source_name, doi)
                continue
            logger.info("%s: found URL %s", source_name, pdf_url[:120])
            try:
                pdf_resp = await client.get(pdf_url)
                if pdf_resp.status_code == 200 and _is_valid_pdf_bytes(pdf_resp.content):
                    dest.write_bytes(pdf_resp.content)
                    logger.info("Downloaded PDF via %s: %s (%d bytes)", source_name, dest.name, len(pdf_resp.content))
                    return dest
                logger.info("%s: invalid PDF response (status=%d, size=%d)", source_name, pdf_resp.status_code, len(pdf_resp.content))
            except Exception as e:
                logger.warning("%s: download failed for %s: %s", source_name, pdf_url[:80], e)
    return None


@router.post("/doi")
async def add_by_doi(body: dict):
    doi_input = body.get("doi", "")
    project = body.get("project")
    doi = extract_doi(doi_input)
    if not doi:
        return {"error": "Invalid DOI"}

    pdf_path = await _fetch_pdf_for_doi(doi)
    if not pdf_path:
        return {"error": "Could not fetch PDF from any open-access source. Please upload manually.", "doi": doi}

    return await _ingest_pdf(pdf_path, project=project, doi=doi)
