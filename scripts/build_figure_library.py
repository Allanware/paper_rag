"""Build the figure library: extract figures/tables from core-paper PDFs and index them for search.

    uv run python scripts/build_figure_library.py              # papers not yet in the library
    uv run python scripts/build_figure_library.py --doi DOI..  # redo these papers
    uv run python scripts/build_figure_library.py --rebuild    # wipe data/figures and redo all

Everything lives under data/figures/. Restart the backend afterwards so its workers
pick up the new index.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

# Add project root to path so we can import backend modules
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import backend.config  # noqa: E402
from backend.figures.extract import extract_figures, make_converter  # noqa: E402
from backend.ingestion.dependencies import get_catalog, get_figure_store  # noqa: E402
from backend.ingestion.pdf_fetcher import is_valid_pdf_file  # noqa: E402
from backend.models import FigureMeta  # noqa: E402


def safe_name(doi: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", doi)


def find_pdf(paper: dict, pdfs: dict[str, Path]) -> Path | None:
    # PDFs are named {doi with / -> _}.pdf, but the case often differs from the catalog DOI
    names = [paper["doi"].replace("/", "_").replace("\\", "_").lower() + ".pdf"]
    if paper.get("pmid"):
        names.append(f"pmc_{paper['pmid']}.pdf")
    return next((pdfs[n] for n in names if n in pdfs and is_valid_pdf_file(pdfs[n])), None)


def search_text(m: FigureMeta) -> str:
    paper = f"{m.paper_title}. {m.paper_authors}. {m.paper_journal} {m.paper_year}"
    return "\n\n".join(x for x in (f"{m.label}. {m.caption}", m.citing, m.section, paper) if x)


def build_paper(paper: dict, pdf: Path, converter, store, images_dir: Path) -> str:
    doi = paper["doi"]
    figures, dropped = extract_figures(converter, pdf)
    out = images_dir / safe_name(doi)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    authors = paper.get("authors") or []
    texts, metas = [], []
    how = Counter(f["how"] for f in figures)
    next_page = [f"p{f['page']} {f['label']}" for f in figures if f["how"] == "next_page"]
    for i, f in enumerate(figures):
        image = f.pop("image")
        # the picture's hash in the name: browsers and the CDN keep a URL's image for a day, so a new picture needs a new URL
        name = f"{safe_name(doi)}/{i:02d}-{hashlib.md5(image.tobytes()).hexdigest()[:8]}"
        image.save(images_dir / f"{name}.png")
        thumb = image.convert("RGB")
        thumb.thumbnail((400, 600))
        thumb.save(images_dir / f"{name}.jpg", quality=82)
        f.pop("how")
        m = FigureMeta(
            paper_id=doi, chunk_index=i, **f,
            image=f"{name}.png", thumb=f"{name}.jpg",
            paper_title=paper.get("title") or "",
            paper_authors=", ".join(authors) if isinstance(authors, list) else str(authors),
            paper_year=int(paper.get("year") or 0),
            paper_journal=paper.get("journal") or "",
        )
        texts.append(search_text(m))
        metas.append(m)
    if metas:
        store.add_chunks(texts, metas)
    line = f"{len(metas)} kept {dict(how)}"
    if next_page:
        line += f" | check next-page captions: {next_page}"
    if dropped:
        line += f" | dropped: {dropped}"
    return line


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doi", nargs="+", help="redo these core papers")
    ap.add_argument("--rebuild", action="store_true", help="delete data/figures and rebuild everything")
    args = ap.parse_args()

    settings = backend.config.settings
    if args.rebuild:
        shutil.rmtree(settings.figures_dir, ignore_errors=True)

    papers = get_catalog().list_all()
    if args.doi:
        wanted = {d.lower() for d in args.doi}
        papers = [p for p in papers if p["doi"].lower() in wanted]
        if missing := wanted - {p["doi"].lower() for p in papers}:
            sys.exit(f"not core papers: {sorted(missing)}")

    raw = settings.raw_dir
    # raw/ last so it wins over a different version of the same paper in backbone/, as in bulk_ingest.find_pdf
    pdfs = {p.name.lower(): p for d in (raw / "backbone", raw) for p in d.glob("*.pdf") if not p.name.startswith("._")}
    store = get_figure_store()
    converter = make_converter()
    images_dir = settings.figures_dir / "images"
    failed: list[str] = []

    for n, paper in enumerate(papers, 1):
        doi = paper["doi"]
        if args.doi:
            store.delete_paper(doi)
        elif store.has_paper(doi):
            continue
        pdf = find_pdf(paper, pdfs)
        if pdf is None:
            print(f"[{n}/{len(papers)}] {doi}: no PDF on disk, skipped", flush=True)
            failed.append(f"{doi} (no PDF)")
            continue
        try:
            print(f"[{n}/{len(papers)}] {doi}: {build_paper(paper, pdf, converter, store, images_dir)}", flush=True)
        except Exception as e:  # one bad PDF must not stop the run
            print(f"[{n}/{len(papers)}] {doi}: FAILED {e!r}", flush=True)
            failed.append(f"{doi} ({e!r})")

    total = len(store.list_all())
    print(f"\nDone. {total} figures/tables in the library.")
    if failed:
        print("Not built:\n  " + "\n  ".join(failed))


if __name__ == "__main__":
    main()
