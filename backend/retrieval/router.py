from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import logging

from backend.auth.dependencies import get_optional_user
from backend.ingestion.dependencies import get_auth_db, get_project_manager
from backend.models import SearchResult
from backend.retrieval.search import retrieve
from backend.retrieval.generator import generate_answer
from backend.retrieval.feedback import self_feedback_loop
from backend.retrieval.verifier import verify_citations

logger = logging.getLogger(__name__)

router = APIRouter(tags=["query"])


class QueryRequest(BaseModel):
    question: str
    project: str | None = None
    core_only: bool = False
    top_k: int = Field(default=15, ge=1, le=200)


_REFS_HEADING_RE = re.compile(
    r"\n\s*(?:#{1,3}\s*)?(?:\*\*)?(?:References|Bibliography)(?:\*\*)?:?\s*\n",
    re.IGNORECASE,
)
_INLINE_CITATION_RE = re.compile(r"\[([^\]]*?\d{4}[a-z]?[^]]*)\](?!\()")
_CITATION_KEY_PREFIX_RE = re.compile(r"(.+?,\s*\d{4}[a-z]?)")


def _normalize_key(key: str) -> str:
    """Normalize a citation key for fuzzy matching against metadata."""
    key = re.sub(r"\s+", " ", key.strip())
    key = key.replace(" and ", " & ")
    return key


def _build_known_key_map(results: list[SearchResult]) -> dict[str, str]:
    known: dict[str, str] = {}
    for r in results:
        raw_key = r.metadata.get("paper_authors", "").strip()
        if raw_key:
            known[_normalize_key(raw_key)] = raw_key
    return known


def _bracket_narrative_citations(answer: str, known_keys: dict[str, str]) -> str:
    """Rewrite 'Quinn et al. (2013)' as 'Quinn et al. [Quinn et al., 2013]' so the verifier,
    reference list and frontend footnotes see it. Only keys of retrieved papers are touched."""
    match = _REFS_HEADING_RE.search(answer)
    body, refs = (answer[: match.start()], answer[match.start() :]) if match else (answer, "")
    for raw_key in known_keys.values():
        names, _, year = raw_key.rpartition(", ")
        if not names:
            continue
        names_re = r"\s+".join("(?:&|and)" if t == "&" else re.escape(t) for t in names.split())
        body = re.sub(
            rf"\b({names_re})\s*\({re.escape(year)}\)",
            lambda m, key=raw_key: f"{m.group(1)} [{key}]",
            body,
        )
    return body + refs


def _canonicalize_citation_fragment(fragment: str, known_keys: dict[str, str]) -> str | None:
    text = re.sub(r"^\[\d+\]\s*", "", fragment.strip())
    text = text.strip("[]")
    normalized_text = _normalize_key(text)

    if normalized_text in known_keys:
        return known_keys[normalized_text]

    prefix_match = _CITATION_KEY_PREFIX_RE.match(text)
    if prefix_match:
        prefix = _normalize_key(prefix_match.group(1))
        if prefix in known_keys:
            return known_keys[prefix]

    for norm_key, raw_key in known_keys.items():
        if norm_key and norm_key in normalized_text:
            return raw_key

    return None


def _normalize_inline_citations(text: str, known_keys: dict[str, str]) -> str:
    def _replace(match: re.Match[str]) -> str:
        parts = [p.strip() for p in match.group(1).split(";") if p.strip()]
        canonical_parts: list[str] = []
        seen: set[str] = set()
        for part in parts:
            canonical = _canonicalize_citation_fragment(part, known_keys)
            if canonical and canonical not in seen:
                seen.add(canonical)
                canonical_parts.append(canonical)
        if not canonical_parts:
            return match.group(0)
        return "[" + "; ".join(canonical_parts) + "]"

    return _INLINE_CITATION_RE.sub(_replace, text)


def _extract_citation_order(text: str, known_keys: dict[str, str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for match in _INLINE_CITATION_RE.finditer(text):
        for part in match.group(1).split(";"):
            canonical = _canonicalize_citation_fragment(part, known_keys)
            if canonical and canonical not in seen:
                seen.add(canonical)
                ordered.append(canonical)
    return ordered


def _split_reference_content(line: str, known_keys: dict[str, str]) -> tuple[str | None, str]:
    cleaned = re.sub(r"^\s*[-*•]\s*", "", line).strip()
    cleaned = re.sub(r"^\[\d+\]\s*", "", cleaned).strip()

    if cleaned.startswith("["):
        closing = cleaned.find("]")
        if closing != -1:
            bracket_inner = cleaned[1:closing]
            canonical = _canonicalize_citation_fragment(bracket_inner, known_keys)
            remainder = cleaned[closing + 1 :].lstrip(" .:-")
            if canonical:
                return canonical, remainder

    canonical = _canonicalize_citation_fragment(cleaned, known_keys)
    if canonical:
        remainder = cleaned[len(canonical) :].lstrip(" .:-")
        return canonical, remainder

    return None, cleaned


def _format_reference_line(raw_key: str, remainder: str, fallback_title: str) -> str:
    remainder = remainder.strip()
    if remainder.startswith("(") and remainder.endswith(")"):
        remainder = remainder[1:-1].strip()
    if not remainder:
        remainder = fallback_title.strip()
    if not remainder:
        return raw_key
    return f"{raw_key}. {remainder}"


def _normalize_references(answer: str, results: list[SearchResult], known_keys: dict[str, str]) -> str:
    match = _REFS_HEADING_RE.search(answer)
    if not match:
        return answer

    body = answer[: match.start()]
    refs_text = answer[match.end() :]
    citation_order = _extract_citation_order(body, known_keys)
    if not citation_order:
        return body + answer[match.start() :]

    title_map = {
        r.metadata.get("paper_authors", "").strip(): r.metadata.get("paper_title", "").strip()
        for r in results
        if r.metadata.get("paper_authors", "").strip()
    }

    ref_lookup: dict[str, str] = {}
    for line in refs_text.splitlines():
        if not line.strip():
            continue
        canonical, remainder = _split_reference_content(line, known_keys)
        if canonical and canonical not in ref_lookup:
            ref_lookup[canonical] = _format_reference_line(
                canonical,
                remainder,
                title_map.get(canonical, ""),
            )

    normalized_lines = [
        ref_lookup.get(key, _format_reference_line(key, "", title_map.get(key, "")))
        for key in citation_order
    ]

    return body + answer[match.start() : match.end()] + "\n".join(normalized_lines)


def _normalize_answer(answer: str, results: list[SearchResult]) -> str:
    known_keys = _build_known_key_map(results)
    if not known_keys:
        return answer

    match = _REFS_HEADING_RE.search(answer)
    if match:
        body = answer[: match.start()]
        refs = answer[match.start() :]
        body = _normalize_inline_citations(body, known_keys)
        answer = body + refs
    else:
        answer = _normalize_inline_citations(answer, known_keys)

    return _normalize_references(answer, results, known_keys)


def _extract_cited_keys(answer: str) -> set[str]:
    """Extract all [Author et al., Year] citation keys from the answer."""
    keys: set[str] = set()
    for match in _INLINE_CITATION_RE.finditer(answer):
        for part in match.group(1).split(";"):
            prefix_match = _CITATION_KEY_PREFIX_RE.match(part.strip())
            if prefix_match:
                keys.add(prefix_match.group(1))
    return keys


def _build_score_map(results: list[SearchResult]) -> dict[str, float]:
    """Map normalized citation key → best reranker score across chunks."""
    scores: dict[str, float] = {}
    for r in results:
        key = _normalize_key(r.metadata.get("paper_authors", ""))
        if key and (key not in scores or r.score > scores[key]):
            scores[key] = r.score
    return scores


def _inject_scores(answer: str, score_map: dict[str, float]) -> str:
    """Append relevance scores to each entry in the References section."""
    match = _REFS_HEADING_RE.search(answer)
    if not match:
        return answer

    before = answer[: match.end()]
    refs_text = answer[match.end() :]

    lines = refs_text.split("\n")
    new_lines = []
    for line in lines:
        norm_line = _normalize_key(line)
        for key, score in score_map.items():
            if key in norm_line:
                line = f"{line.rstrip()} (relevance: {score:.2f})"
                break
        new_lines.append(line)

    return before + "\n".join(new_lines)


@router.post("/query")
async def query(req: QueryRequest, user: dict | None = Depends(get_optional_user)):
    if req.project:
        if user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        pm = get_project_manager()
        if pm.get(req.project) is None:
            raise HTTPException(status_code=404, detail=f"Project '{req.project}' does not exist")
        db = get_auth_db()
        if not user.get("is_admin") and not db.is_project_member(req.project, user["sub"]):
            raise HTTPException(status_code=403, detail="Not a member of this project")
    # Without a project scope, restrict to core papers unless admin
    core_only = req.core_only
    if not req.project and not (user and user.get("is_admin")):
        core_only = True
    # Stage 1-2: Hybrid retrieval + reranking
    results = retrieve(req.question, top_k=req.top_k, project=req.project, core_only=core_only)

    if not results:
        return {"answer": "No relevant papers found.", "references": []}

    # Stage 3: Answer generation from raw chunks
    try:
        answer = generate_answer(req.question, results)
    except Exception as e:
        logger.exception("Answer generation failed: %s", e)
        raise HTTPException(
            status_code=503,
            detail="All configured LLM providers failed. Check ANTHROPIC_* and GEMINI_* settings.",
        ) from e

    # Stage 4: Self-feedback re-retrieval loop
    answer, results = self_feedback_loop(
        req.question, answer, results, project=req.project, core_only=core_only,
    )

    answer = _bracket_narrative_citations(answer, _build_known_key_map(results))

    # Stage 5: Citation verification (non-fatal — return unverified answer on failure)
    try:
        verified_answer = verify_citations(answer, results)
    except Exception as e:
        logger.warning("Citation verification failed, returning unverified answer: %s", e)
        verified_answer = answer

    verified_answer = _normalize_answer(verified_answer, results)

    # Inject reranker relevance scores into the References section
    score_map = _build_score_map(results)
    final_answer = _inject_scores(verified_answer, score_map)

    # Build structured references for cited papers
    cited_keys = _extract_cited_keys(final_answer)
    # Normalize cited keys so "and" vs "&" mismatches are resolved
    cited_normalized = {_normalize_key(k) for k in cited_keys}
    paper_best: dict[str, dict] = {}
    for r in results:
        meta = r.metadata
        raw_key = meta.get("paper_authors", "")
        norm_key = _normalize_key(raw_key)
        if raw_key not in cited_keys and norm_key not in cited_normalized:
            continue
        pid = meta.get("paper_id", "")
        if pid not in paper_best or r.score > paper_best[pid]["relevance_score"]:
            paper_best[pid] = {
                "citation_key": raw_key,
                "title": meta.get("paper_title", ""),
                "section": meta.get("section_path", ""),
                "summary": r.text[:300],
                "paper_id": pid,
                "relevance_score": r.score,
            }

    return {"answer": final_answer, "references": list(paper_best.values())}
