"""Compare retrieval quality between 1000-char and 2000-char chunk sizes.

Re-chunks a sample of already-parsed PDFs into two temporary ChromaDB
collections and runs queries against both side-by-side.

Usage:
    uv run python scripts/compare_chunk_sizes.py "How do people fit FLIM decays?"
    uv run python scripts/compare_chunk_sizes.py "What is the optical redox ratio?"
    uv run python scripts/compare_chunk_sizes.py --rebuild "your query"   # force re-chunk
"""

from __future__ import annotations

import argparse
import sys
import textwrap
import time
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import chromadb

from backend.config import settings
from backend.ingestion.chunker import chunk_sections
from backend.ingestion.embedder import Embedder
from backend.ingestion.parser import parse_pdf

SAMPLE_SIZE = 10  # number of papers to re-chunk
DATA_DIR = settings.data_dir
COMPARE_DIR = DATA_DIR / "chunk_compare"
CHUNK_SIZES = [1000, 2000]
TOP_K = 5


def get_sample_pdfs(n: int) -> list[Path]:
    """Pick a diverse sample of PDFs by file size (small, medium, large)."""
    pdfs = [
        p for p in (DATA_DIR / "raw").glob("*.pdf")
        if not p.name.startswith("._")           # skip macOS resource forks
        and not p.name.startswith("upload")       # skip temp uploads
        and p.stat().st_size > 10_000             # skip tiny/corrupt files
    ]
    if not pdfs:
        print("No PDFs found in data/raw/")
        sys.exit(1)
    # Sort by size, pick evenly spaced
    pdfs.sort(key=lambda p: p.stat().st_size)
    if len(pdfs) <= n:
        return pdfs
    step = len(pdfs) / n
    return [pdfs[int(i * step)] for i in range(n)]


def build_collections(
    embedder: Embedder,
    force_rebuild: bool = False,
) -> dict[int, chromadb.Collection]:
    """Parse sample PDFs, chunk at each size, embed, and store."""
    COMPARE_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(COMPARE_DIR))

    collections = {}
    for size in CHUNK_SIZES:
        name = f"chunks_{size}"
        existing = [c.name for c in client.list_collections()]
        if name in existing and not force_rebuild:
            col = client.get_collection(name)
            if col.count() > 0:
                print(f"  [{size}-char] Using cached collection ({col.count()} chunks)")
                collections[size] = col
                continue
            # Empty collection, rebuild
            client.delete_collection(name)

        if name in existing and force_rebuild:
            client.delete_collection(name)

        col = client.create_collection(
            name=name,
            metadata={"hnsw:space": "cosine"},
        )
        collections[size] = col

    # If both are cached, skip parsing
    if all(collections[s].count() > 0 for s in CHUNK_SIZES):
        return collections

    # Parse and chunk
    pdfs = get_sample_pdfs(SAMPLE_SIZE)
    print(f"\nParsing {len(pdfs)} PDFs...")

    for i, pdf_path in enumerate(pdfs):
        doi = pdf_path.stem.replace("_", "/")
        print(f"  [{i+1}/{len(pdfs)}] {doi}...", end=" ", flush=True)

        try:
            parsed = parse_pdf(pdf_path)
        except Exception as e:
            print(f"SKIP ({e})")
            continue

        for size in CHUNK_SIZES:
            col = collections[size]
            if col.count() > 0 and not force_rebuild:
                continue

            chunks = chunk_sections(parsed.sections, max_chunk_size=size, overlap=int(size * 0.2))
            texts = [c["text"] for c in chunks]
            if not texts:
                continue

            embeddings = embedder.embed(texts)
            ids = [f"{doi}::chunk{j}" for j in range(len(chunks))]
            metadatas = [
                {
                    "doi": doi,
                    "title": parsed.title or doi,
                    "section_path": c.get("section_path", ""),
                    "chunk_type": c.get("chunk_type", "text"),
                    "chunk_size_setting": size,
                }
                for c in chunks
            ]

            col.add(ids=ids, embeddings=embeddings, documents=texts, metadatas=metadatas)

        print("OK")

    for size in CHUNK_SIZES:
        print(f"  [{size}-char] {collections[size].count()} chunks total")

    return collections


def query_and_compare(
    query: str,
    collections: dict[int, chromadb.Collection],
    embedder: Embedder,
    top_k: int = TOP_K,
) -> None:
    """Run the same query against both collections and print results side-by-side."""
    q_embedding = embedder.embed([query])[0]

    print(f"\n{'=' * 100}")
    print(f"QUERY: {query}")
    print(f"{'=' * 100}")

    for size in CHUNK_SIZES:
        col = collections[size]
        results = col.query(
            query_embeddings=[q_embedding],
            n_results=top_k,
            include=["documents", "metadatas", "distances"],
        )

        print(f"\n{'─' * 50}")
        print(f"  {size}-char chunks  |  {col.count()} total chunks")
        print(f"{'─' * 50}")

        for j in range(len(results["ids"][0])):
            doc = results["documents"][0][j]
            meta = results["metadatas"][0][j]
            dist = results["distances"][0][j]
            similarity = 1 - dist  # cosine distance → similarity

            title = meta.get("title", "?")[:60]
            section = meta.get("section_path", "?")
            chunk_type = meta.get("chunk_type", "text")

            print(f"\n  #{j+1}  sim={similarity:.3f}  |  {title}")
            print(f"       section: {section}  |  type: {chunk_type}  |  {len(doc)} chars")
            # Show wrapped preview
            preview = doc[:300].replace("\n", " ")
            for line in textwrap.wrap(preview, width=90):
                print(f"       {line}")
            if len(doc) > 300:
                print(f"       [...{len(doc) - 300} more chars...]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare chunk size retrieval quality")
    parser.add_argument("query", nargs="?", help="Query to test")
    parser.add_argument("--rebuild", action="store_true", help="Force re-parse and re-chunk")
    args = parser.parse_args()

    print("Loading embedder...")
    embedder = Embedder(settings.embedding_model)

    print("Building/loading collections...")
    collections = build_collections(embedder, force_rebuild=args.rebuild)

    if args.query:
        query_and_compare(args.query, collections, embedder)
    else:
        # Interactive mode
        print("\nEnter queries to compare (Ctrl+C to quit):\n")
        while True:
            try:
                query = input("Query> ").strip()
                if not query:
                    continue
                query_and_compare(query, collections, embedder)
            except (KeyboardInterrupt, EOFError):
                print("\nDone.")
                break


if __name__ == "__main__":
    main()
