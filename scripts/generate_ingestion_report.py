"""Generate a human-readable ingestion report as Markdown."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

# Resolve paths relative to the repo root
REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "data" / "metadata.db"
OUTPUT_PATH = Path.home() / "Desktop" / "ingestion-report.md"


def generate_report(db_path: Path = DB_PATH, output_path: Path = OUTPUT_PATH) -> None:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # Summary stats
    summary = conn.execute("""
        SELECT
            count(*) AS total,
            sum(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success,
            sum(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
            coalesce(sum(chunk_count), 0) AS total_chunks
        FROM ingestion_records
    """).fetchone()

    total = summary["total"]
    avg_chunks = summary["total_chunks"] // total if total else 0

    # Project counts
    projects = conn.execute(
        "SELECT project, count(*) AS cnt FROM project_papers GROUP BY project ORDER BY project"
    ).fetchall()

    # Successful papers — join catalog_papers first, fall back to project_papers
    papers = conn.execute("""
        SELECT i.doi, i.chunk_count, i.title, i.timestamp, i.paper_id,
               coalesce(c.year, p.year) AS year,
               coalesce(c.journal, p.journal) AS journal,
               coalesce(c.authors, p.authors) AS authors
        FROM ingestion_records i
        LEFT JOIN catalog_papers c ON lower(i.doi) = c.doi_lower
        LEFT JOIN (
            SELECT doi_lower, year, journal, authors,
                   row_number() OVER (PARTITION BY doi_lower ORDER BY rowid) AS rn
            FROM project_papers
        ) p ON lower(i.doi) = p.doi_lower AND p.rn = 1
        WHERE i.status = 'success'
        ORDER BY i.timestamp DESC
    """).fetchall()

    # Failed papers
    failed = conn.execute("""
        SELECT doi, title, error, timestamp
        FROM ingestion_records
        WHERE status = 'failed'
        ORDER BY timestamp DESC
    """).fetchall()

    # Project assignments
    assignments = conn.execute("""
        SELECT project, doi, title, year
        FROM project_papers
        ORDER BY project, year DESC
    """).fetchall()

    conn.close()

    # Chunk distribution buckets
    buckets = [
        ("1-50", 1, 50),
        ("51-100", 51, 100),
        ("101-150", 101, 150),
        ("151-200", 151, 200),
        ("201-250", 201, 250),
        ("251-300", 251, 300),
        ("300+", 301, 99999),
    ]
    chunk_counts = [p["chunk_count"] for p in papers]
    bucket_rows = []
    for label, lo, hi in buckets:
        matching = [c for c in chunk_counts if lo <= c <= hi]
        if matching:
            bucket_rows.append((label, len(matching), min(matching), max(matching)))

    # Find extremes
    if chunk_counts:
        max_chunks = max(chunk_counts)
        min_chunks = min(chunk_counts)
        max_paper = next(p for p in papers if p["chunk_count"] == max_chunks)
        min_paper = next(p for p in papers if p["chunk_count"] == min_chunks)
    else:
        max_paper = min_paper = None

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = []
    lines.append("# Skalalab Vault — Ingestion Report")
    lines.append(f"\n*Generated: {now}*")

    # Summary
    lines.append("\n## Summary\n")
    lines.append("| Metric | Value |")
    lines.append("|--------|-------|")
    lines.append(f"| Total papers ingested | {summary['total']} |")
    lines.append(f"| Successful | {summary['success']} |")
    lines.append(f"| Failed | {summary['failed']} |")
    lines.append(f"| Total chunks | {summary['total_chunks']:,} |")
    lines.append(f"| Avg chunks/paper | {avg_chunks} |")
    if projects:
        for p in projects:
            lines.append(f"| Project: {p['project']} | {p['cnt']} papers |")
    else:
        lines.append("| Project assignments | 0 (all in core library) |")

    # Storage locations
    lines.append("\n## Where Metadata Lives\n")
    lines.append("| Storage | Location | What it stores |")
    lines.append("|---------|----------|----------------|")
    lines.append("| SQLite DB | `data/metadata.db` | Paper catalog, ingestion log, project assignments |")
    lines.append("| ChromaDB | `data/chroma/` | Chunks with embeddings + per-chunk metadata |")
    lines.append("| BM25 index | `data/bm25_index.json` | Lexical search index |")
    lines.append("| PDF cache | `data/raw/` | Downloaded PDFs |")

    # Successful papers table
    lines.append("\n## All Ingested Papers (sorted by date ingested, newest first)\n")
    lines.append("| Chunks | Year | DOI | Title | First Author |")
    lines.append("|-------:|-----:|-----|-------|-------------|")
    for p in papers:
        authors = ""
        if p["authors"]:
            a = json.loads(p["authors"])
            if a:
                authors = f"{a[0]} et al." if len(a) > 1 else a[0]
        title = (p["title"] or "").replace("<i>", "").replace("</i>", "")
        if len(title) > 90:
            title = title[:87] + "..."
        year = p["year"] or "?"
        lines.append(f"| {p['chunk_count']} | {year} | {p['doi']} | {title} | {authors} |")

    # Failed papers
    if failed:
        lines.append("\n## Failed Ingestions\n")
        lines.append("| DOI | Title | Error |")
        lines.append("|-----|-------|-------|")
        for f in failed:
            title = (f["title"] or "")[:60]
            error = (f["error"] or "")[:80]
            lines.append(f"| {f['doi']} | {title} | {error} |")

    # Project assignments
    if assignments:
        lines.append("\n## Project Assignments\n")
        lines.append("| Project | DOI | Title | Year |")
        lines.append("|---------|-----|-------|------|")
        for a in assignments:
            title = (a["title"] or "")[:70]
            lines.append(f"| {a['project']} | {a['doi']} | {title} | {a['year'] or '?'} |")

    # Chunk distribution
    lines.append("\n## Chunk Distribution\n")
    lines.append("| Range | Papers | Chunk range |")
    lines.append("|-------|-------:|-------------|")
    for label, count, lo, hi in bucket_rows:
        lines.append(f"| {label} | {count} | {lo}–{hi} |")

    if max_paper:
        first_author_max = ""
        if max_paper["authors"]:
            a = json.loads(max_paper["authors"])
            first_author_max = a[0] if a else ""
        lines.append(f"\n**Largest:** {max_chunks} chunks — {first_author_max} ({max_paper['year']})")
    if min_paper:
        first_author_min = ""
        if min_paper["authors"]:
            a = json.loads(min_paper["authors"])
            first_author_min = a[0] if a else ""
        lines.append(f"**Smallest:** {min_chunks} chunks — {first_author_min} ({min_paper['year']})")

    # Notes
    lines.append("\n## Notes\n")
    lines.append("- Chunk size: ~1000 chars with 200 char overlap")
    lines.append("- Embeddings: BAAI/bge-m3 (1024-dim)")
    lines.append(f"- Regenerate: `uv run python scripts/generate_ingestion_report.py`")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n")
    print(f"Report written to {output_path} ({total} papers, {summary['total_chunks']:,} chunks)")


if __name__ == "__main__":
    generate_report()
