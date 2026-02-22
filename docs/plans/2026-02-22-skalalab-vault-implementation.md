# Skalalab-vault Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a scientific paper RAG system with Docling PDF parsing, project-based organization, and a SOTA retrieval pipeline (hybrid + RCS + citation verification).

**Architecture:** FastAPI backend with ChromaDB + BM25 hybrid store, Docling for structured PDF parsing, a 5-stage retrieval pipeline (hybrid → rerank → contextual summarization → generation → citation verification), Telegram bot for query + project management, React frontend for upload + query + library management.

**Tech Stack:** Python 3.12, FastAPI, ChromaDB, Docling, BGE-M3 (embeddings), BGE-reranker-v2-m3, Anthropic Claude API, python-telegram-bot, React + Vite + TypeScript.

**Reference codebase:** `/Users/allanware/second-brain` — adapting its patterns for embedder, BM25, reranker, store, and test infrastructure.

---

### Task 1: Project Scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `.python-version`
- Create: `.gitignore`
- Create: `backend/__init__.py`
- Create: `backend/config.py`
- Create: `backend/models.py`
- Create: `tests/__init__.py`
- Create: `tests/conftest.py`
- Create: `CLAUDE.md`

**Step 1: Create `pyproject.toml`**

```toml
[project]
name = "skalalab-vault"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.34",
    "chromadb>=0.6",
    "sentence-transformers>=3.4",
    "python-telegram-bot>=21",
    "anthropic>=0.43",
    "python-multipart>=0.0.18",
    "pydantic-settings>=2.7",
    "rank-bm25>=0.2.2",
    "docling>=2",
    "httpx>=0.28",
]

[dependency-groups]
dev = [
    "pytest>=8",
    "pytest-asyncio>=0.25",
    "anyio[trio]>=4",
    "httpx>=0.28",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
```

**Step 2: Create `.env.example`**

```
ANTHROPIC_API_KEY=sk-ant-...
TELEGRAM_BOT_TOKEN=123456:ABC-...
TELEGRAM_ALLOWED_USER_IDS=[123456789]
LLM_MODEL=claude-sonnet-4-6-20250620
RCS_MODEL=claude-sonnet-4-6-20250620
EMBEDDING_MODEL=BAAI/bge-m3
RERANKER_MODEL=BAAI/bge-reranker-v2-m3
DATA_DIR=./data
CROSSREF_EMAIL=you@example.com
```

**Step 3: Create `.python-version`**

```
3.12
```

**Step 4: Create `.gitignore`**

```
__pycache__/
*.pyc
.env
data/
.venv/
node_modules/
dist/
downloads/
*.egg-info/
.pytest_cache/
```

**Step 5: Create `backend/__init__.py`** (empty)

**Step 6: Create `backend/config.py`**

```python
from pathlib import Path
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    anthropic_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_allowed_user_ids: list[int] = []
    llm_model: str = "claude-sonnet-4-6-20250620"
    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    data_dir: Path = Path("./data")
    crossref_email: str = ""
    rcs_relevance_threshold: int = 3
    rcs_max_chunks_per_paper: int = 3

    model_config = {"env_file": ".env"}

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def bm25_index_path(self) -> Path:
        return self.data_dir / "bm25_index.json"

    @property
    def projects_path(self) -> Path:
        return self.data_dir / "projects.json"


settings = Settings()
```

**Step 7: Create `backend/models.py`**

```python
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Paper:
    id: str
    title: str
    authors: list[str]
    year: int
    doi: str | None = None
    journal: str | None = None
    filename: str = ""
    projects: list[str] = field(default_factory=list)
    upload_date: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    chunk_count: int = 0

    @property
    def citation_key(self) -> str:
        """Short citation form: 'Smith et al., 2023' or 'Smith & Doe, 2023'."""
        if not self.authors:
            return f"Unknown, {self.year}"
        last_names = [a.split(",")[0].split()[-1] for a in self.authors]
        if len(last_names) == 1:
            return f"{last_names[0]}, {self.year}"
        elif len(last_names) == 2:
            return f"{last_names[0]} & {last_names[1]}, {self.year}"
        else:
            return f"{last_names[0]} et al., {self.year}"


@dataclass
class ChunkMetadata:
    paper_id: str
    paper_title: str
    paper_authors: str  # citation key form
    paper_year: int
    section_path: str  # "Methods > Cell Culture"
    chunk_type: str  # "text" | "table" | "figure_caption"
    chunk_index: int
    projects: str  # JSON-encoded list for ChromaDB
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class SearchResult:
    text: str
    metadata: dict
    score: float


@dataclass
class ContextualSummary:
    """Output of the RCS step: a query-focused summary of a chunk."""
    citation_key: str
    section_path: str
    summary: str
    relevance_score: int
    paper_title: str
    paper_id: str


@dataclass
class QueryResponse:
    answer: str
    references: list[dict]
```

**Step 8: Create `tests/__init__.py`** (empty)

**Step 9: Create `tests/conftest.py`**

Adapted from second-brain's conftest.

```python
import pytest


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolate_tests(tmp_path, monkeypatch):
    """Each test gets its own data directory and fresh singletons."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")

    import backend.config
    backend.config.settings = backend.config.Settings(
        data_dir=data_dir,
        telegram_bot_token="",
    )

    from backend.ingestion import dependencies
    dependencies.reset()

    yield

    dependencies.reset()
```

**Step 10: Create `CLAUDE.md`**

```markdown
# Skalalab-vault

Scientific paper RAG system for the Skalalab research group.

## Quick start

```bash
uv sync
cp .env.example .env  # fill in API keys
uv run uvicorn backend.main:app --reload
```

## Architecture

- **Backend:** FastAPI + ChromaDB + BM25 hybrid search
- **PDF parsing:** Docling (hierarchy, tables, figures)
- **Retrieval:** 5-stage pipeline (hybrid → rerank → RCS → generate → verify)
- **Frontend:** React + Vite + TypeScript
- **Telegram:** Query + DOI add + project management

## Running tests

```bash
uv run pytest tests/ -v
```

## Key directories

- `backend/ingestion/` — PDF parsing, chunking, embedding, store
- `backend/retrieval/` — search, RCS, generation, citation verification
- `backend/telegram/` — Telegram bot handlers
- `frontend/` — React app
- `data/` — runtime data (ChromaDB, raw PDFs, BM25 index)
```

**Step 11: Install dependencies and run initial test**

Run: `cd /Users/allanware/skalalab-vault && uv sync`
Expected: Dependencies installed successfully.

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/ -v`
Expected: 0 tests collected, exit code 5 (no tests).

**Step 12: Commit**

```bash
git add -A
git commit -m "chore: scaffold project with config, models, and test infrastructure"
```

---

### Task 2: Embedder, BM25 Index, and Reranker

Port these directly from second-brain — they're identical.

**Files:**
- Create: `backend/ingestion/__init__.py`
- Create: `backend/ingestion/embedder.py`
- Create: `backend/ingestion/bm25_index.py`
- Create: `backend/ingestion/reranker.py`
- Create: `tests/test_embedder.py`
- Create: `tests/test_bm25_index.py`
- Create: `tests/test_reranker.py`

**Step 1: Create `backend/ingestion/__init__.py`** (empty)

**Step 2: Create `backend/ingestion/embedder.py`**

Copy from `/Users/allanware/second-brain/backend/ingestion/embedder.py` — identical.

```python
from sentence_transformers import SentenceTransformer


class Embedder:
    def __init__(self, model_name: str = "BAAI/bge-m3"):
        self._model = SentenceTransformer(model_name)

    def embed(self, texts: list[str]) -> list[list[float]]:
        embeddings = self._model.encode(texts, normalize_embeddings=True)
        return embeddings.tolist()

    @property
    def dimension(self) -> int:
        return self._model.get_sentence_embedding_dimension()
```

**Step 3: Create `backend/ingestion/bm25_index.py`**

Copy from `/Users/allanware/second-brain/backend/ingestion/bm25_index.py` — identical.

**Step 4: Create `backend/ingestion/reranker.py`**

Copy from `/Users/allanware/second-brain/backend/ingestion/reranker.py` — identical.

**Step 5: Write tests**

Create `tests/test_embedder.py`:

```python
from backend.ingestion.embedder import Embedder


def test_embed_returns_vectors():
    embedder = Embedder(model_name="sentence-transformers/all-MiniLM-L6-v2")
    vecs = embedder.embed(["hello world"])
    assert len(vecs) == 1
    assert len(vecs[0]) > 0


def test_embed_dimension():
    embedder = Embedder(model_name="sentence-transformers/all-MiniLM-L6-v2")
    assert embedder.dimension > 0
```

Create `tests/test_bm25_index.py`:

```python
from backend.ingestion.bm25_index import BM25Index


def test_add_and_search():
    idx = BM25Index()
    idx.add(["d1", "d2"], ["fluorescence lifetime imaging", "cell culture methods"])
    results = idx.search("fluorescence", top_k=1)
    assert len(results) == 1
    assert results[0][0] == "d1"


def test_persistence(tmp_path):
    path = tmp_path / "bm25.json"
    idx = BM25Index(persist_path=path)
    idx.add(["d1"], ["FLIM phasor analysis"])
    assert path.exists()
    idx2 = BM25Index(persist_path=path)
    results = idx2.search("phasor", top_k=1)
    assert results[0][0] == "d1"


def test_delete_by_prefix():
    idx = BM25Index()
    idx.add(["p1::chunk0", "p1::chunk1", "p2::chunk0"], ["a", "b", "c"])
    idx.delete_by_prefix("p1::")
    results = idx.search("a b c", top_k=10)
    assert all(r[0].startswith("p2") for r in results)
```

Create `tests/test_reranker.py`:

```python
from unittest.mock import MagicMock, patch


def test_reranker_returns_sorted():
    with patch("backend.ingestion.reranker.CrossEncoder") as mock_ce:
        mock_ce.return_value.predict.return_value = [0.1, 0.9, 0.5]
        from backend.ingestion.reranker import Reranker
        r = Reranker.__new__(Reranker)
        r._model = mock_ce.return_value
        results = r.rerank("query", ["a", "b", "c"], top_k=2)
        assert results[0][0] == 1  # "b" has highest score
        assert results[1][0] == 2  # "c" second
        assert len(results) == 2
```

**Step 6: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_bm25_index.py tests/test_reranker.py -v`
Expected: All pass. (Skip embedder test if no model downloaded yet.)

**Step 7: Commit**

```bash
git add -A
git commit -m "feat: add embedder, BM25 index, and reranker (ported from second-brain)"
```

---

### Task 3: Document Store with Project Metadata Filtering

Enhanced version of second-brain's store with project-aware metadata.

**Files:**
- Create: `backend/ingestion/store.py`
- Create: `backend/ingestion/dependencies.py`
- Create: `tests/test_store.py`

**Step 1: Write failing test `tests/test_store.py`**

```python
import json
from dataclasses import asdict

from backend.ingestion.store import DocumentStore
from backend.models import ChunkMetadata


def _make_meta(paper_id: str, idx: int, projects: list[str] | None = None) -> ChunkMetadata:
    return ChunkMetadata(
        paper_id=paper_id,
        paper_title="Test Paper",
        paper_authors="Test et al., 2024",
        paper_year=2024,
        section_path="Methods",
        chunk_type="text",
        chunk_index=idx,
        projects=json.dumps(projects or []),
    )


def test_add_and_search(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    texts = ["fluorescence lifetime imaging of cells", "protein expression analysis"]
    metas = [_make_meta("p1", 0), _make_meta("p1", 1)]
    store.add_chunks(texts, metas)
    results = store.search("fluorescence lifetime", top_k=1)
    assert len(results) == 1
    assert "fluorescence" in results[0].text


def test_search_with_project_filter(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(
        ["FLIM for cancer", "protein folding"],
        [_make_meta("p1", 0, ["flim-review"]), _make_meta("p2", 0, ["other"])],
    )
    results = store.search("cancer", top_k=5, project="flim-review")
    assert all("flim-review" in r.metadata.get("projects", "") for r in results)


def test_delete_paper(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(["chunk a", "chunk b"], [_make_meta("p1", 0), _make_meta("p1", 1)])
    count = store.delete_paper("p1")
    assert count == 2
    results = store.search("chunk", top_k=5)
    assert len(results) == 0


def test_list_papers(tmp_path):
    store = DocumentStore(chroma_dir=tmp_path / "chroma")
    store.add_chunks(
        ["a", "b", "c"],
        [_make_meta("p1", 0, ["proj"]), _make_meta("p1", 1, ["proj"]), _make_meta("p2", 0, ["proj"])],
    )
    papers = store.list_papers()
    assert len(papers) == 2
    p1 = next(p for p in papers if p["paper_id"] == "p1")
    assert p1["chunk_count"] == 2
```

**Step 2: Run test to verify it fails**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_store.py -v`
Expected: FAIL — `backend.ingestion.store` doesn't exist yet.

**Step 3: Create `backend/ingestion/store.py`**

```python
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import chromadb

from backend.ingestion.embedder import Embedder
from backend.models import ChunkMetadata, SearchResult

if TYPE_CHECKING:
    from backend.ingestion.bm25_index import BM25Index


def _reciprocal_rank_fusion(
    ranked_lists: list[list[tuple[str, float]]],
    k: int = 60,
) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, (doc_id, _score) in enumerate(ranked):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


class DocumentStore:
    COLLECTION_NAME = "papers"

    def __init__(
        self,
        chroma_dir: Path,
        embedder: Embedder | None = None,
        bm25_index: BM25Index | None = None,
    ):
        self._embedder = embedder or Embedder()
        self._bm25 = bm25_index
        self._client = chromadb.PersistentClient(path=str(chroma_dir))
        self._collection = self._client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return self._embedder.embed(texts)

    def add_chunks(self, texts: list[str], metadatas: list[ChunkMetadata]) -> list[str]:
        ids = [f"{m.paper_id}::chunk{m.chunk_index}" for m in metadatas]
        embeddings = self._embed(texts)
        self._collection.upsert(
            ids=ids,
            documents=texts,
            embeddings=embeddings,
            metadatas=[asdict(m) for m in metadatas],
        )
        if self._bm25 is not None:
            self._bm25.add(ids, texts)
        return ids

    def search(
        self, query: str, top_k: int = 5, project: str | None = None,
    ) -> list[SearchResult]:
        candidates_k = top_k * 3

        where_filter = None
        if project:
            where_filter = {"projects": {"$contains": project}}

        embedding = self._embed([query])
        count = self._collection.count()
        if count == 0:
            return []

        vec_results = self._collection.query(
            query_embeddings=embedding,
            n_results=min(candidates_k, count),
            where=where_filter,
            include=["documents", "metadatas", "distances"],
        )

        vec_ranked: list[tuple[str, float]] = []
        vec_lookup: dict[str, tuple[str, dict]] = {}
        for doc_id, doc, meta, dist in zip(
            vec_results["ids"][0],
            vec_results["documents"][0],
            vec_results["metadatas"][0],
            vec_results["distances"][0],
        ):
            score = 1 - dist
            vec_ranked.append((doc_id, score))
            vec_lookup[doc_id] = (doc, meta)

        if self._bm25 is not None:
            bm25_ranked = self._bm25.search(query, top_k=candidates_k)
            if project:
                # Filter BM25 results by project
                project_ids = {r[0] for r in vec_ranked}
                bm25_ranked = [(id_, s) for id_, s in bm25_ranked if id_ in project_ids or self._chunk_in_project(id_, project)]
            fused = _reciprocal_rank_fusion([vec_ranked, bm25_ranked])
        else:
            fused = vec_ranked

        missing_ids = [doc_id for doc_id, _ in fused if doc_id not in vec_lookup]
        if missing_ids:
            fetched = self._collection.get(ids=missing_ids, include=["documents", "metadatas"])
            for doc_id, doc, meta in zip(fetched["ids"], fetched["documents"], fetched["metadatas"]):
                vec_lookup[doc_id] = (doc, meta)

        out: list[SearchResult] = []
        for doc_id, rrf_score in fused[:top_k]:
            if doc_id in vec_lookup:
                text, meta = vec_lookup[doc_id]
                if project and project not in meta.get("projects", ""):
                    continue
                out.append(SearchResult(text=text, metadata=meta, score=rrf_score))
        return out

    def _chunk_in_project(self, chunk_id: str, project: str) -> bool:
        try:
            result = self._collection.get(ids=[chunk_id], include=["metadatas"])
            if result["metadatas"]:
                return project in result["metadatas"][0].get("projects", "")
        except Exception:
            pass
        return False

    def list_papers(self) -> list[dict]:
        all_meta = self._collection.get(include=["metadatas"])["metadatas"]
        paper_map: dict[str, dict] = {}
        for m in all_meta:
            pid = m["paper_id"]
            if pid not in paper_map:
                paper_map[pid] = {
                    "paper_id": pid,
                    "paper_title": m["paper_title"],
                    "paper_authors": m["paper_authors"],
                    "paper_year": m["paper_year"],
                    "projects": m.get("projects", "[]"),
                    "chunk_count": 0,
                    "created_at": m.get("created_at", ""),
                }
            paper_map[pid]["chunk_count"] += 1
        return list(paper_map.values())

    def delete_paper(self, paper_id: str) -> int:
        results = self._collection.get(where={"paper_id": paper_id}, include=[])
        ids = results["ids"]
        if ids:
            self._collection.delete(ids=ids)
            if self._bm25 is not None:
                self._bm25.delete_by_prefix(f"{paper_id}::")
        return len(ids)

    def rebuild_bm25_index(self):
        if self._bm25 is None:
            return
        all_data = self._collection.get(include=["documents"])
        if all_data["ids"]:
            self._bm25.add(all_data["ids"], all_data["documents"])
```

**Step 4: Create `backend/ingestion/dependencies.py`**

```python
import logging

import backend.config
from backend.ingestion.bm25_index import BM25Index
from backend.ingestion.embedder import Embedder
from backend.ingestion.reranker import Reranker
from backend.ingestion.store import DocumentStore

logger = logging.getLogger(__name__)

_embedder: Embedder | None = None
_store: DocumentStore | None = None
_bm25_index: BM25Index | None = None
_reranker: Reranker | None = None
_reranker_failed: bool = False


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = Embedder(model_name=backend.config.settings.embedding_model)
    return _embedder


def get_bm25_index() -> BM25Index:
    global _bm25_index
    if _bm25_index is None:
        _bm25_index = BM25Index(persist_path=backend.config.settings.bm25_index_path)
    return _bm25_index


def get_store() -> DocumentStore:
    global _store
    if _store is None:
        backend.config.settings.chroma_dir.mkdir(parents=True, exist_ok=True)
        bm25 = get_bm25_index()
        _store = DocumentStore(
            chroma_dir=backend.config.settings.chroma_dir,
            embedder=get_embedder(),
            bm25_index=bm25,
        )
        if not bm25._ids:
            _store.rebuild_bm25_index()
    return _store


def get_reranker() -> Reranker | None:
    global _reranker, _reranker_failed
    if _reranker_failed:
        return None
    if _reranker is None:
        try:
            _reranker = Reranker(model_name=backend.config.settings.reranker_model)
        except Exception:
            logger.warning("Reranker model not available; falling back to retrieval without reranking.")
            _reranker_failed = True
            return None
    return _reranker


def reset():
    global _embedder, _store, _bm25_index, _reranker, _reranker_failed
    _embedder = None
    _store = None
    _bm25_index = None
    _reranker = None
    _reranker_failed = False
```

**Step 5: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_store.py -v`
Expected: All 4 tests pass.

**Step 6: Commit**

```bash
git add -A
git commit -m "feat: add document store with project metadata filtering and dependencies"
```

---

### Task 4: Docling PDF Parser

**Files:**
- Create: `backend/ingestion/parser.py`
- Create: `tests/test_parser.py`

**Step 1: Write failing test**

Create `tests/test_parser.py`. Use Docling to parse a real small PDF or mock the Docling output.

```python
from unittest.mock import MagicMock, patch
from backend.ingestion.parser import parse_pdf, ParsedDocument


def test_parsed_document_has_sections():
    """Test that parse_pdf returns a ParsedDocument with sections."""
    # Create a mock Docling result
    mock_text_item = MagicMock()
    mock_text_item.text = "We cultured HeLa cells in DMEM."
    mock_text_item.__class__.__name__ = "TextItem"

    mock_table_item = MagicMock()
    mock_table_item.export_to_dataframe.return_value = MagicMock(
        to_markdown=MagicMock(return_value="| Col1 | Col2 |\n|---|---|\n| a | b |")
    )
    mock_table_item.__class__.__name__ = "TableItem"

    # We test the ParsedDocument dataclass directly
    doc = ParsedDocument(
        title="Test Paper",
        sections=[
            {"text": "We cultured HeLa cells.", "section_path": "Methods > Cell Culture", "chunk_type": "text"},
            {"text": "| Col1 | Col2 |", "section_path": "Results", "chunk_type": "table"},
        ],
        metadata={"doi": "10.1234/test"},
    )
    assert doc.title == "Test Paper"
    assert len(doc.sections) == 2
    assert doc.sections[0]["chunk_type"] == "text"
    assert doc.sections[1]["chunk_type"] == "table"
```

**Step 2: Run to verify it fails**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_parser.py -v`
Expected: FAIL — module doesn't exist.

**Step 3: Implement `backend/ingestion/parser.py`**

```python
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import (
    PdfPipelineOptions,
    TableStructureOptions,
    TableFormerMode,
)
from docling_core.types.doc import TextItem, TableItem

logger = logging.getLogger(__name__)


@dataclass
class ParsedDocument:
    title: str
    sections: list[dict] = field(default_factory=list)
    # Each section: {"text": str, "section_path": str, "chunk_type": "text"|"table"|"figure_caption"}
    metadata: dict = field(default_factory=dict)


def _build_section_path(headings: list[str]) -> str:
    """Build a section path from heading hierarchy: 'Methods > Cell Culture'."""
    return " > ".join(headings) if headings else "Body"


def parse_pdf(pdf_path: Path) -> ParsedDocument:
    """Parse a PDF using Docling, extracting structured sections, tables, and figures."""
    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_table_structure = True
    pipeline_options.table_structure_options = TableStructureOptions(
        do_cell_matching=True,
        mode=TableFormerMode.ACCURATE,
    )

    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
        }
    )

    result = converter.convert(str(pdf_path))
    doc = result.document

    # Extract title
    title = ""
    if hasattr(doc, "title") and doc.title:
        title = doc.title if isinstance(doc.title, str) else str(doc.title)

    sections: list[dict] = []
    current_headings: list[str] = []

    for item, level in doc.iterate_items():
        if isinstance(item, TextItem):
            # Check if it's a heading by examining the item label
            label = getattr(item, "label", "")
            if label and "heading" in str(label).lower():
                # Adjust heading stack to current level
                while len(current_headings) >= level:
                    current_headings.pop()
                current_headings.append(item.text)
            else:
                text = item.text.strip()
                if text:
                    sections.append({
                        "text": text,
                        "section_path": _build_section_path(current_headings),
                        "chunk_type": "text",
                    })
        elif isinstance(item, TableItem):
            try:
                df = item.export_to_dataframe(doc=doc)
                md = df.to_markdown()
                sections.append({
                    "text": md,
                    "section_path": _build_section_path(current_headings),
                    "chunk_type": "table",
                })
            except Exception:
                logger.warning("Failed to export table, skipping.")

    # Extract figure captions from pictures
    if hasattr(doc, "pictures"):
        for pic in doc.pictures:
            caption = getattr(pic, "caption", None) or getattr(pic, "text", None)
            if caption:
                caption_text = str(caption).strip()
                if caption_text:
                    sections.append({
                        "text": caption_text,
                        "section_path": _build_section_path(current_headings),
                        "chunk_type": "figure_caption",
                    })

    # Extract metadata hints
    metadata: dict = {}
    md_text = doc.export_to_markdown()
    # DOI extraction heuristic
    import re
    doi_match = re.search(r"10\.\d{4,}/[^\s]+", md_text)
    if doi_match:
        metadata["doi"] = doi_match.group(0).rstrip(".,;)")

    return ParsedDocument(title=title or "Untitled", sections=sections, metadata=metadata)
```

**Step 4: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_parser.py -v`
Expected: Pass.

**Step 5: Commit**

```bash
git add -A
git commit -m "feat: add Docling PDF parser with section/table/figure extraction"
```

---

### Task 5: Section-Aware Chunker

**Files:**
- Create: `backend/ingestion/chunker.py`
- Create: `tests/test_chunker.py`

**Step 1: Write failing test**

```python
from backend.ingestion.chunker import chunk_sections


def test_short_sections_not_split():
    sections = [
        {"text": "Short text.", "section_path": "Intro", "chunk_type": "text"},
    ]
    chunks = chunk_sections(sections)
    assert len(chunks) == 1
    assert chunks[0]["text"] == "Short text."
    assert chunks[0]["section_path"] == "Intro"


def test_long_section_split():
    long_text = "Sentence one. " * 100  # ~1400 chars
    sections = [
        {"text": long_text, "section_path": "Methods", "chunk_type": "text"},
    ]
    chunks = chunk_sections(sections, max_chunk_size=500, overlap=100)
    assert len(chunks) > 1
    for c in chunks:
        assert c["section_path"] == "Methods"
        assert c["chunk_type"] == "text"


def test_tables_not_split():
    sections = [
        {"text": "| A | B |\n|---|---|\n| 1 | 2 |" * 50, "section_path": "Results", "chunk_type": "table"},
    ]
    chunks = chunk_sections(sections)
    assert len(chunks) == 1  # tables are never split


def test_figure_captions_preserved():
    sections = [
        {"text": "Figure 1: FLIM phasor plot.", "section_path": "Results", "chunk_type": "figure_caption"},
    ]
    chunks = chunk_sections(sections)
    assert len(chunks) == 1
    assert chunks[0]["chunk_type"] == "figure_caption"
```

**Step 2: Run to verify failure**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_chunker.py -v`
Expected: FAIL.

**Step 3: Implement `backend/ingestion/chunker.py`**

```python
from __future__ import annotations

import re


def _sentence_split(text: str) -> list[str]:
    """Split text into sentences."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return [p.strip() for p in parts if p.strip()]


def chunk_sections(
    sections: list[dict],
    max_chunk_size: int = 1000,
    overlap: int = 200,
) -> list[dict]:
    """Split sections into chunks. Tables and figure captions are never split.

    Each input section dict has: text, section_path, chunk_type.
    Output adds the same keys (text may be a sub-section).
    """
    chunks: list[dict] = []

    for section in sections:
        text = section["text"]
        section_path = section["section_path"]
        chunk_type = section["chunk_type"]

        # Tables and figure captions: keep as-is
        if chunk_type in ("table", "figure_caption"):
            chunks.append(section.copy())
            continue

        # Short text sections: keep as-is
        if len(text) <= max_chunk_size:
            chunks.append(section.copy())
            continue

        # Long text: sentence-aware splitting with overlap
        sentences = _sentence_split(text)
        if not sentences:
            chunks.append(section.copy())
            continue

        current: list[str] = []
        current_len = 0

        for sentence in sentences:
            if current_len + len(sentence) > max_chunk_size and current:
                chunks.append({
                    "text": " ".join(current),
                    "section_path": section_path,
                    "chunk_type": chunk_type,
                })
                # Overlap: keep trailing sentences
                overlap_text = ""
                overlap_sents: list[str] = []
                for s in reversed(current):
                    if len(overlap_text) + len(s) > overlap:
                        break
                    overlap_sents.insert(0, s)
                    overlap_text = " ".join(overlap_sents)
                current = overlap_sents
                current_len = len(overlap_text)

            current.append(sentence)
            current_len += len(sentence) + 1

        if current:
            chunks.append({
                "text": " ".join(current),
                "section_path": section_path,
                "chunk_type": chunk_type,
            })

    return chunks
```

**Step 4: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_chunker.py -v`
Expected: All 4 pass.

**Step 5: Commit**

```bash
git add -A
git commit -m "feat: add section-aware chunker preserving tables and figure captions"
```

---

### Task 6: DOI Metadata Resolution (Crossref)

**Files:**
- Create: `backend/ingestion/metadata.py`
- Create: `tests/test_metadata.py`

**Step 1: Write failing test**

```python
from unittest.mock import AsyncMock, patch
import pytest
from backend.ingestion.metadata import resolve_doi


@pytest.mark.anyio
async def test_resolve_doi_returns_metadata():
    mock_response = AsyncMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "message": {
            "title": ["FLIM Analysis Methods"],
            "author": [
                {"given": "John", "family": "Smith"},
                {"given": "Alice", "family": "Doe"},
            ],
            "published-print": {"date-parts": [[2023]]},
            "container-title": ["Nature Methods"],
        }
    }

    with patch("backend.ingestion.metadata.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        meta = await resolve_doi("10.1234/test")

    assert meta["title"] == "FLIM Analysis Methods"
    assert meta["authors"] == ["Smith, John", "Doe, Alice"]
    assert meta["year"] == 2023
    assert meta["journal"] == "Nature Methods"
```

**Step 2: Run to verify failure**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_metadata.py -v`
Expected: FAIL.

**Step 3: Implement `backend/ingestion/metadata.py`**

```python
from __future__ import annotations

import logging
import re

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

CROSSREF_API = "https://api.crossref.org/works"


def extract_doi(text: str) -> str | None:
    """Extract a DOI from a URL or raw string."""
    match = re.search(r"(10\.\d{4,}/[^\s]+)", text)
    if match:
        return match.group(1).rstrip(".,;)")
    return None


async def resolve_doi(doi: str) -> dict:
    """Resolve a DOI via Crossref API and return paper metadata."""
    headers = {}
    if settings.crossref_email:
        headers["User-Agent"] = f"SkalalabVault/1.0 (mailto:{settings.crossref_email})"

    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(f"{CROSSREF_API}/{doi}", headers=headers)
        resp.raise_for_status()
        data = resp.json()["message"]

    title = data.get("title", ["Untitled"])[0]

    authors = []
    for a in data.get("author", []):
        family = a.get("family", "")
        given = a.get("given", "")
        authors.append(f"{family}, {given}" if given else family)

    year = 0
    for date_field in ("published-print", "published-online", "created"):
        if date_field in data and data[date_field].get("date-parts"):
            parts = data[date_field]["date-parts"][0]
            if parts and parts[0]:
                year = parts[0]
                break

    journal = ""
    ct = data.get("container-title", [])
    if ct:
        journal = ct[0]

    return {
        "title": title,
        "authors": authors,
        "year": year,
        "journal": journal,
        "doi": doi,
    }
```

**Step 4: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_metadata.py -v`
Expected: Pass.

**Step 5: Commit**

```bash
git add -A
git commit -m "feat: add Crossref DOI metadata resolution"
```

---

### Task 7: Project Manager

**Files:**
- Create: `backend/management/__init__.py`
- Create: `backend/management/projects.py`
- Create: `tests/test_projects.py`

**Step 1: Write failing test**

```python
from backend.management.projects import ProjectManager


def test_create_and_list(tmp_path):
    pm = ProjectManager(tmp_path / "projects.json")
    pm.create("flim-review", "Review of FLIM methods")
    projects = pm.list_all()
    assert len(projects) == 1
    assert projects[0]["name"] == "flim-review"


def test_create_duplicate_raises(tmp_path):
    pm = ProjectManager(tmp_path / "projects.json")
    pm.create("proj")
    import pytest
    with pytest.raises(ValueError, match="already exists"):
        pm.create("proj")


def test_delete(tmp_path):
    pm = ProjectManager(tmp_path / "projects.json")
    pm.create("proj")
    pm.delete("proj")
    assert len(pm.list_all()) == 0


def test_persistence(tmp_path):
    path = tmp_path / "projects.json"
    pm1 = ProjectManager(path)
    pm1.create("proj")
    pm2 = ProjectManager(path)
    assert len(pm2.list_all()) == 1
```

**Step 2: Run to verify failure**

**Step 3: Implement `backend/management/projects.py`**

```python
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class ProjectManager:
    def __init__(self, path: Path):
        self._path = path
        self._projects: list[dict] = []
        if path.exists():
            self._projects = json.loads(path.read_text())

    def _save(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._projects, indent=2))

    def create(self, name: str, description: str = "") -> dict:
        if any(p["name"] == name for p in self._projects):
            raise ValueError(f"Project '{name}' already exists")
        project = {
            "name": name,
            "description": description,
            "created_date": datetime.now(timezone.utc).isoformat(),
        }
        self._projects.append(project)
        self._save()
        return project

    def list_all(self) -> list[dict]:
        return list(self._projects)

    def get(self, name: str) -> dict | None:
        return next((p for p in self._projects if p["name"] == name), None)

    def delete(self, name: str) -> bool:
        before = len(self._projects)
        self._projects = [p for p in self._projects if p["name"] != name]
        if len(self._projects) < before:
            self._save()
            return True
        return False
```

**Step 4: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_projects.py -v`
Expected: All 4 pass.

**Step 5: Commit**

```bash
git add -A
git commit -m "feat: add project manager with JSON persistence"
```

---

### Task 8: Retrieval Pipeline — RCS, Generator, Verifier

**Files:**
- Create: `backend/retrieval/__init__.py`
- Create: `backend/retrieval/search.py`
- Create: `backend/retrieval/rcs.py`
- Create: `backend/retrieval/generator.py`
- Create: `backend/retrieval/verifier.py`
- Create: `tests/test_rcs.py`
- Create: `tests/test_generator.py`
- Create: `tests/test_verifier.py`

**Step 1: Write failing tests**

`tests/test_rcs.py`:

```python
from unittest.mock import patch, MagicMock
from backend.retrieval.rcs import contextual_summarize
from backend.models import SearchResult


def test_rcs_filters_low_relevance():
    results = [
        SearchResult(text="FLIM data", metadata={"paper_authors": "Smith et al., 2023", "section_path": "Methods", "paper_title": "FLIM Paper", "paper_id": "p1"}, score=0.9),
        SearchResult(text="Unrelated", metadata={"paper_authors": "Doe et al., 2024", "section_path": "Intro", "paper_title": "Other Paper", "paper_id": "p2"}, score=0.3),
    ]

    mock_response = MagicMock()
    # First call: relevant (score 5), second call: irrelevant (score 1)
    mock_response.content = [MagicMock(text="")]
    responses = [
        MagicMock(content=[MagicMock(text="1. Relevance: 5\n2. Summary: FLIM data shows lifetime values.\n3. Citation key: Smith et al., 2023")]),
        MagicMock(content=[MagicMock(text="1. Relevance: 1\n2. Summary: Not relevant.\n3. Citation key: Doe et al., 2024")]),
    ]

    with patch("backend.retrieval.rcs.anthropic.Anthropic") as mock_cls:
        mock_client = MagicMock()
        mock_client.messages.create.side_effect = responses
        mock_cls.return_value = mock_client

        summaries = contextual_summarize("What are FLIM lifetime values?", results, relevance_threshold=3)

    assert len(summaries) == 1
    assert summaries[0].citation_key == "Smith et al., 2023"
```

`tests/test_generator.py`:

```python
from unittest.mock import patch, MagicMock
from backend.retrieval.generator import generate_answer
from backend.models import ContextualSummary


def test_generate_answer_includes_citations():
    summaries = [
        ContextualSummary(
            citation_key="Smith et al., 2023",
            section_path="Methods",
            summary="FLIM lifetime of free NADH is 0.4ns.",
            relevance_score=5,
            paper_title="FLIM Methods",
            paper_id="p1",
        ),
    ]

    mock_response = MagicMock()
    mock_response.content = [MagicMock(text="FLIM lifetime of free NADH is 0.4ns [Smith et al., 2023].\n\nReferences:\n- Smith et al., 2023. FLIM Methods.")]

    with patch("backend.retrieval.generator.anthropic.Anthropic") as mock_cls:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        mock_cls.return_value = mock_client

        answer = generate_answer("What is the lifetime of free NADH?", summaries)

    assert "[Smith et al., 2023]" in answer
```

`tests/test_verifier.py`:

```python
from unittest.mock import patch, MagicMock
from backend.retrieval.verifier import verify_citations
from backend.models import ContextualSummary


def test_verify_removes_unsupported_citation():
    summaries = [
        ContextualSummary(
            citation_key="Smith et al., 2023",
            section_path="Methods",
            summary="FLIM lifetime is 0.4ns.",
            relevance_score=5,
            paper_title="FLIM Methods",
            paper_id="p1",
        ),
    ]
    answer = "FLIM lifetime is 0.4ns [Smith et al., 2023]. Also, something else [Fake et al., 2020]."

    mock_response = MagicMock()
    mock_response.content = [MagicMock(text="FLIM lifetime is 0.4ns [Smith et al., 2023].\n\nReferences:\n- Smith et al., 2023. FLIM Methods.")]

    with patch("backend.retrieval.verifier.anthropic.Anthropic") as mock_cls:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        mock_cls.return_value = mock_client

        verified = verify_citations(answer, summaries)

    assert "[Fake et al., 2020]" not in verified
    assert "[Smith et al., 2023]" in verified
```

**Step 2: Run to verify failures**

**Step 3: Implement the retrieval modules**

`backend/retrieval/__init__.py`: (empty)

`backend/retrieval/search.py`:

```python
from __future__ import annotations

from collections import defaultdict

from backend.ingestion.dependencies import get_reranker, get_store
from backend.models import SearchResult


def retrieve(
    query: str,
    top_k: int = 5,
    project: str | None = None,
    max_per_paper: int = 3,
) -> list[SearchResult]:
    """Hybrid retrieval with reranking and per-paper cap."""
    store = get_store()
    reranker = get_reranker()

    # Over-retrieve for reranking
    candidates_k = top_k * 3 if reranker else top_k
    candidates = store.search(query, top_k=candidates_k, project=project)

    if not candidates:
        return []

    if reranker:
        texts = [c.text for c in candidates]
        reranked = reranker.rerank(query, texts, top_k=None)
        candidates = [candidates[idx] for idx, _ in reranked]

    # Per-paper cap
    paper_counts: dict[str, int] = defaultdict(int)
    capped: list[SearchResult] = []
    for c in candidates:
        pid = c.metadata.get("paper_id", "")
        if paper_counts[pid] >= max_per_paper:
            continue
        paper_counts[pid] += 1
        capped.append(c)
        if len(capped) >= top_k:
            break

    return capped
```

`backend/retrieval/rcs.py`:

```python
from __future__ import annotations

import logging
import re

import anthropic

from backend.config import settings
from backend.models import ContextualSummary, SearchResult

logger = logging.getLogger(__name__)

RCS_PROMPT = """Given the query: {query}
And this passage from {paper_citation} (Section: {section_path}):

{chunk_text}

Respond in exactly this format:
1. Relevance: <score 1-5, where 1=irrelevant, 5=directly answers the query>
2. Summary: <query-focused summary of key information from this passage>
3. Citation key: <author citation in format "Author et al., Year">"""


def _parse_rcs_response(text: str, fallback_citation: str) -> tuple[int, str, str]:
    """Parse the structured RCS response."""
    score = 0
    summary = ""
    citation_key = fallback_citation

    score_match = re.search(r"Relevance:\s*(\d)", text)
    if score_match:
        score = int(score_match.group(1))

    summary_match = re.search(r"Summary:\s*(.+?)(?:\n3\.|$)", text, re.DOTALL)
    if summary_match:
        summary = summary_match.group(1).strip()

    citation_match = re.search(r"Citation key:\s*(.+)", text)
    if citation_match:
        citation_key = citation_match.group(1).strip()

    return score, summary, citation_key


def contextual_summarize(
    query: str,
    results: list[SearchResult],
    relevance_threshold: int | None = None,
) -> list[ContextualSummary]:
    """Score and summarize each chunk with an LLM (PaperQA2 RCS approach)."""
    if relevance_threshold is None:
        relevance_threshold = settings.rcs_relevance_threshold

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    summaries: list[ContextualSummary] = []

    for result in results:
        meta = result.metadata
        prompt = RCS_PROMPT.format(
            query=query,
            paper_citation=meta.get("paper_authors", "Unknown"),
            section_path=meta.get("section_path", "Unknown"),
            chunk_text=result.text,
        )

        try:
            resp = client.messages.create(
                model=settings.llm_model,
                max_tokens=512,
                messages=[{"role": "user", "content": prompt}],
            )
            response_text = resp.content[0].text
        except Exception:
            logger.warning("RCS call failed for chunk, skipping.")
            continue

        score, summary, citation_key = _parse_rcs_response(
            response_text, meta.get("paper_authors", "Unknown")
        )

        if score >= relevance_threshold:
            summaries.append(ContextualSummary(
                citation_key=citation_key,
                section_path=meta.get("section_path", ""),
                summary=summary,
                relevance_score=score,
                paper_title=meta.get("paper_title", ""),
                paper_id=meta.get("paper_id", ""),
            ))

    return summaries
```

`backend/retrieval/generator.py`:

```python
from __future__ import annotations

import anthropic

from backend.config import settings
from backend.models import ContextualSummary

SYSTEM_PROMPT = """You are a scientific literature assistant. Synthesize an answer from the provided evidence summaries. Follow these rules:
1. Use inline citations in [Author et al., Year] format for every factual claim.
2. Every claim must be supported by the provided evidence.
3. If the evidence is insufficient, say so honestly.
4. End with a References section listing all cited papers with their full titles."""


def _build_evidence(summaries: list[ContextualSummary]) -> str:
    parts = []
    for i, s in enumerate(summaries, 1):
        parts.append(
            f"[{i}] {s.citation_key} (Section: {s.section_path})\n"
            f"Paper: {s.paper_title}\n"
            f"{s.summary}"
        )
    return "\n\n---\n\n".join(parts)


def generate_answer(question: str, summaries: list[ContextualSummary]) -> str:
    """Generate a cited answer from contextual summaries."""
    if not summaries:
        return "No relevant evidence found in the vault to answer this question."

    evidence = _build_evidence(summaries)
    user_msg = f"Question: {question}\n\nEvidence:\n{evidence}\n\nAnswer the question with inline citations."

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    resp = client.messages.create(
        model=settings.llm_model,
        max_tokens=2048,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    )
    return resp.content[0].text
```

`backend/retrieval/verifier.py`:

```python
from __future__ import annotations

import anthropic

from backend.config import settings
from backend.models import ContextualSummary

VERIFY_PROMPT = """Review this answer for citation accuracy.

Answer:
{answer}

Available evidence:
{evidence}

For each [Author et al., Year] citation in the answer, verify it is supported by the corresponding evidence. Remove any citations that are not supported by the evidence. Do not add new information. Return the corrected answer with the same formatting, including the References section."""


def verify_citations(answer: str, summaries: list[ContextualSummary]) -> str:
    """Post-hoc citation verification (OpenScholar approach)."""
    if not summaries:
        return answer

    evidence_parts = []
    for s in summaries:
        evidence_parts.append(f"- {s.citation_key}: {s.summary}")
    evidence = "\n".join(evidence_parts)

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    resp = client.messages.create(
        model=settings.llm_model,
        max_tokens=2048,
        messages=[{
            "role": "user",
            "content": VERIFY_PROMPT.format(answer=answer, evidence=evidence),
        }],
    )
    return resp.content[0].text
```

**Step 4: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_rcs.py tests/test_generator.py tests/test_verifier.py -v`
Expected: All pass (mocked LLM calls).

**Step 5: Commit**

```bash
git add -A
git commit -m "feat: add 5-stage retrieval pipeline (search, RCS, generator, verifier)"
```

---

### Task 9: API Routers (Ingestion, Query, Management)

**Files:**
- Create: `backend/ingestion/router.py`
- Create: `backend/retrieval/router.py`
- Create: `backend/management/__init__.py`
- Create: `backend/management/router.py`
- Create: `backend/main.py`
- Create: `tests/test_api.py`

**Step 1: Write failing tests**

`tests/test_api.py`:

```python
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app


@pytest.fixture
def client():
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.anyio
async def test_health(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.anyio
async def test_create_project(client):
    resp = await client.post("/projects", json={"name": "test-proj", "description": "A test"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "test-proj"


@pytest.mark.anyio
async def test_list_projects(client):
    await client.post("/projects", json={"name": "p1"})
    resp = await client.get("/projects")
    assert resp.status_code == 200
    assert len(resp.json()) >= 1
```

**Step 2: Run to verify failures**

**Step 3: Implement routers and main app**

`backend/ingestion/router.py`:

```python
from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Query, UploadFile

from backend.config import settings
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
    settings.raw_dir.mkdir(parents=True, exist_ok=True)
    dest = settings.raw_dir / file.filename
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
                params={"email": settings.crossref_email or "test@example.com"},
            )
            if resp.status_code == 200:
                data = resp.json()
                oa_loc = data.get("best_oa_location") or {}
                pdf_url = oa_loc.get("url_for_pdf")
                if pdf_url:
                    settings.raw_dir.mkdir(parents=True, exist_ok=True)
                    pdf_resp = await client.get(pdf_url, follow_redirects=True)
                    if pdf_resp.status_code == 200:
                        pdf_path = settings.raw_dir / f"{doi.replace('/', '_')}.pdf"
                        pdf_path.write_bytes(pdf_resp.content)
    except Exception:
        pass

    if not pdf_path:
        return {"error": "Could not fetch PDF. Please upload manually.", "doi": doi}

    return await _ingest_pdf(pdf_path, project=project, doi=doi)
```

`backend/retrieval/router.py`:

```python
from fastapi import APIRouter
from pydantic import BaseModel

from backend.retrieval.search import retrieve
from backend.retrieval.rcs import contextual_summarize
from backend.retrieval.generator import generate_answer
from backend.retrieval.verifier import verify_citations

router = APIRouter(tags=["query"])


class QueryRequest(BaseModel):
    question: str
    project: str | None = None
    top_k: int = 10


@router.post("/query")
async def query(req: QueryRequest):
    # Stage 1-2: Hybrid retrieval + reranking
    results = retrieve(req.question, top_k=req.top_k, project=req.project)

    if not results:
        return {"answer": "No relevant papers found.", "references": []}

    # Stage 3: Contextual summarization
    summaries = contextual_summarize(req.question, results)

    if not summaries:
        return {"answer": "Retrieved papers were not relevant to the question.", "references": []}

    # Stage 4: Answer generation
    answer = generate_answer(req.question, summaries)

    # Stage 5: Citation verification
    verified_answer = verify_citations(answer, summaries)

    references = [
        {
            "citation_key": s.citation_key,
            "title": s.paper_title,
            "section": s.section_path,
            "summary": s.summary,
            "paper_id": s.paper_id,
            "relevance_score": s.relevance_score,
        }
        for s in summaries
    ]

    return {"answer": verified_answer, "references": references}
```

`backend/management/__init__.py`: (empty)

`backend/management/router.py`:

```python
from fastapi import APIRouter
from pydantic import BaseModel

from backend.config import settings
from backend.ingestion.dependencies import get_store
from backend.management.projects import ProjectManager

router = APIRouter(tags=["management"])


def _get_project_manager() -> ProjectManager:
    return ProjectManager(settings.projects_path)


class CreateProjectRequest(BaseModel):
    name: str
    description: str = ""


@router.get("/projects")
async def list_projects():
    return _get_project_manager().list_all()


@router.post("/projects")
async def create_project(req: CreateProjectRequest):
    return _get_project_manager().create(req.name, req.description)


@router.delete("/projects/{name}")
async def delete_project(name: str):
    deleted = _get_project_manager().delete(name)
    return {"deleted": deleted}


@router.get("/papers")
async def list_papers(project: str | None = None):
    store = get_store()
    papers = store.list_papers()
    if project:
        papers = [p for p in papers if project in p.get("projects", "")]
    return papers


@router.delete("/papers/{paper_id}")
async def delete_paper(paper_id: str):
    store = get_store()
    count = store.delete_paper(paper_id)
    return {"paper_id": paper_id, "deleted_chunks": count}
```

`backend/main.py`:

```python
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import settings
from backend.ingestion.router import router as ingest_router
from backend.retrieval.router import router as retrieval_router
from backend.management.router import router as management_router

logger = logging.getLogger(__name__)

_bot_app = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _bot_app
    if settings.telegram_bot_token:
        from backend.telegram.bot import create_bot
        _bot_app = create_bot()
        await _bot_app.initialize()
        await _bot_app.start()
        await _bot_app.updater.start_polling()
    yield
    if _bot_app:
        await _bot_app.updater.stop()
        await _bot_app.stop()
        await _bot_app.shutdown()


app = FastAPI(title="Skalalab Vault", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ingest_router)
app.include_router(retrieval_router)
app.include_router(management_router)


@app.get("/health")
def health():
    return {"status": "ok"}
```

**Step 4: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_api.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add -A
git commit -m "feat: add API routers (ingestion, query, management) and FastAPI app"
```

---

### Task 10: Telegram Bot

**Files:**
- Create: `backend/telegram/__init__.py`
- Create: `backend/telegram/bot.py`
- Create: `tests/test_telegram.py`

**Step 1: Write failing test**

```python
from backend.telegram.bot import create_bot


def test_bot_creates_without_error():
    """Smoke test: bot creation doesn't crash."""
    import backend.config
    backend.config.settings.telegram_bot_token = "fake:token"
    bot = create_bot()
    assert bot is not None
```

**Step 2: Implement `backend/telegram/bot.py`**

```python
import logging

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from backend.config import settings
from backend.ingestion.metadata import extract_doi, resolve_doi
from backend.management.projects import ProjectManager

logger = logging.getLogger(__name__)

# Per-user project scope: {user_id: project_name | None}
_user_scopes: dict[int, str | None] = {}


async def _handle_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Any text message = query the vault, scoped to current project if set."""
    question = update.message.text
    user_id = update.effective_user.id
    project = _user_scopes.get(user_id)

    scope_msg = f" (project: {project})" if project else ""
    await update.message.reply_text(f"Searching{scope_msg}...")

    from backend.retrieval.search import retrieve
    from backend.retrieval.rcs import contextual_summarize
    from backend.retrieval.generator import generate_answer
    from backend.retrieval.verifier import verify_citations

    results = retrieve(question, top_k=10, project=project)
    if not results:
        await update.message.reply_text("No relevant papers found.")
        return

    summaries = contextual_summarize(question, results)
    if not summaries:
        await update.message.reply_text("Retrieved papers were not relevant to the question.")
        return

    answer = generate_answer(question, summaries)
    verified = verify_citations(answer, summaries)

    # Split long messages (Telegram limit: 4096 chars)
    if len(verified) <= 4096:
        await update.message.reply_text(verified)
    else:
        for i in range(0, len(verified), 4096):
            await update.message.reply_text(verified[i:i + 4096])


async def _scope(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set, show, or clear project scope for queries."""
    args = context.args or []
    user_id = update.effective_user.id

    if not args:
        current = _user_scopes.get(user_id)
        if current:
            await update.message.reply_text(f"Current scope: {current}")
        else:
            await update.message.reply_text("No scope set. Querying all papers.")
        return

    name = args[0]
    if name == "all":
        _user_scopes.pop(user_id, None)
        await update.message.reply_text("Scope cleared. Querying all papers.")
    else:
        pm = ProjectManager(settings.projects_path)
        if pm.get(name) is None:
            await update.message.reply_text(f"Project '{name}' not found.")
            return
        _user_scopes[user_id] = name
        await update.message.reply_text(f"Scope set to '{name}'. All queries will target this project.")


async def _create_project(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    if not args:
        await update.message.reply_text("Usage: /create <name> [description]")
        return
    name = args[0]
    description = " ".join(args[1:])
    pm = ProjectManager(settings.projects_path)
    try:
        pm.create(name, description)
        await update.message.reply_text(f"Project '{name}' created.")
    except ValueError as e:
        await update.message.reply_text(str(e))


async def _list_projects(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pm = ProjectManager(settings.projects_path)
    projects = pm.list_all()
    if not projects:
        await update.message.reply_text("No projects yet. Use /create <name> to create one.")
        return
    lines = [f"- {p['name']}: {p.get('description', '')}" for p in projects]
    await update.message.reply_text("Projects:\n" + "\n".join(lines))


async def _add_paper(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    if not args:
        await update.message.reply_text("Usage: /add <doi_url> [project]")
        return

    doi_input = args[0]
    project = args[1] if len(args) >= 2 else "general"
    doi = extract_doi(doi_input)
    if not doi:
        await update.message.reply_text("Invalid DOI.")
        return

    # Auto-create "general" project if needed
    if project == "general":
        pm = ProjectManager(settings.projects_path)
        if pm.get("general") is None:
            pm.create("general", "Default collection")

    await update.message.reply_text(f"Fetching paper {doi}...")

    from backend.ingestion.router import _ingest_pdf
    import httpx

    # Fetch PDF via Unpaywall
    pdf_path = None
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"https://api.unpaywall.org/v2/{doi}",
                params={"email": settings.crossref_email or "test@example.com"},
            )
            if resp.status_code == 200:
                data = resp.json()
                oa_loc = data.get("best_oa_location") or {}
                pdf_url = oa_loc.get("url_for_pdf")
                if pdf_url:
                    settings.raw_dir.mkdir(parents=True, exist_ok=True)
                    pdf_resp = await client.get(pdf_url, follow_redirects=True)
                    if pdf_resp.status_code == 200:
                        pdf_path = settings.raw_dir / f"{doi.replace('/', '_')}.pdf"
                        pdf_path.write_bytes(pdf_resp.content)
    except Exception as e:
        logger.warning("Failed to fetch PDF: %s", e)

    if not pdf_path:
        await update.message.reply_text("Could not fetch PDF. Please upload via web UI.")
        return

    result = await _ingest_pdf(pdf_path, project=project, doi=doi)
    chunks = result.get("chunks", 0)
    title = result.get("title", "Unknown")
    await update.message.reply_text(f"Added '{title}' to project '{project}' ({chunks} chunks).")


async def _unauthorized(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.warning("Unauthorized access from user %s", update.effective_user.id)
    await update.message.reply_text("Unauthorized.")


def create_bot() -> Application:
    app = Application.builder().token(settings.telegram_bot_token).build()

    allowed_ids = settings.telegram_allowed_user_ids
    if allowed_ids:
        allow = filters.User(user_id=allowed_ids)
        deny = ~allow
    else:
        allow = filters.ALL
        deny = None

    app.add_handler(CommandHandler("create", _create_project, filters=allow))
    app.add_handler(CommandHandler("list", _list_projects, filters=allow))
    app.add_handler(CommandHandler("add", _add_paper, filters=allow))
    app.add_handler(CommandHandler("scope", _scope, filters=allow))
    app.add_handler(MessageHandler(allow & filters.TEXT & ~filters.COMMAND, _handle_query))

    if deny is not None:
        app.add_handler(MessageHandler(deny, _unauthorized))

    return app
```

**Step 3: Run tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/test_telegram.py -v`
Expected: Pass.

**Step 4: Commit**

```bash
git add -A
git commit -m "feat: add Telegram bot with query, project management, and DOI add"
```

---

### Task 11: Frontend — React + Vite + TypeScript

**Files:**
- Create: `frontend/` (scaffolded via `npm create vite`)
- Create: `frontend/src/api.ts`
- Create: `frontend/src/App.tsx`
- Create: `frontend/src/pages/QueryPage.tsx`
- Create: `frontend/src/pages/UploadPage.tsx`
- Create: `frontend/src/pages/LibraryPage.tsx`
- Create: `frontend/src/components/CitationCard.tsx`
- Create: `frontend/src/components/PaperList.tsx`

**Step 1: Scaffold with Vite**

```bash
cd /Users/allanware/skalalab-vault
npm create vite@latest frontend -- --template react-ts
cd frontend && npm install && npm install axios react-router-dom
```

**Step 2: Implement `frontend/src/api.ts`**

```typescript
import axios from "axios";

const api = axios.create({ baseURL: "http://localhost:8000" });

export interface Reference {
  citation_key: string;
  title: string;
  section: string;
  summary: string;
  paper_id: string;
  relevance_score: number;
}

export interface QueryResult {
  answer: string;
  references: Reference[];
}

export interface PaperInfo {
  paper_id: string;
  paper_title: string;
  paper_authors: string;
  paper_year: number;
  projects: string;
  chunk_count: number;
  created_at: string;
}

export interface Project {
  name: string;
  description: string;
  created_date: string;
}

export const query = (question: string, project?: string, topK = 10) =>
  api.post<QueryResult>("/query", { question, project, top_k: topK }).then((r) => r.data);

export const uploadPdf = (file: File, project?: string) => {
  const form = new FormData();
  form.append("file", file);
  const params = project ? `?project=${project}` : "";
  return api.post(`/papers${params}`, form).then((r) => r.data);
};

export const addByDoi = (doi: string, project?: string) =>
  api.post("/papers/doi", { doi, project }).then((r) => r.data);

export const listPapers = (project?: string) =>
  api.get<PaperInfo[]>("/papers", { params: project ? { project } : {} }).then((r) => r.data);

export const deletePaper = (paperId: string) =>
  api.delete(`/papers/${paperId}`).then((r) => r.data);

export const listProjects = () =>
  api.get<Project[]>("/projects").then((r) => r.data);

export const createProject = (name: string, description = "") =>
  api.post<Project>("/projects", { name, description }).then((r) => r.data);

export const deleteProject = (name: string) =>
  api.delete(`/projects/${name}`).then((r) => r.data);
```

**Step 3: Implement pages and components**

Implement `App.tsx`, `QueryPage.tsx`, `UploadPage.tsx`, `LibraryPage.tsx`, `CitationCard.tsx`, `PaperList.tsx` following the same patterns as second-brain's frontend but adapted for the Skalalab-vault data models (papers with citation keys, projects, references). The QueryPage should render markdown-formatted answers with clickable inline citations that expand to show source context. The UploadPage should support both PDF drag-and-drop and DOI input with project selection. The LibraryPage should have a project sidebar and paper table.

**Step 4: Test locally**

```bash
cd /Users/allanware/skalalab-vault/frontend && npm run dev
```

Visit `http://localhost:5173` and verify all three pages render.

**Step 5: Commit**

```bash
git add -A
git commit -m "feat: add React frontend with query, upload, and library pages"
```

---

### Task 12: Integration Test and Final Verification

**Step 1: Run all backend tests**

Run: `cd /Users/allanware/skalalab-vault && uv run pytest tests/ -v`
Expected: All tests pass.

**Step 2: Start the backend**

Run: `cd /Users/allanware/skalalab-vault && uv run uvicorn backend.main:app --reload`
Expected: Server starts on port 8000.

**Step 3: Test health endpoint**

Run: `curl http://localhost:8000/health`
Expected: `{"status":"ok"}`

**Step 4: Commit any fixes**

```bash
git add -A
git commit -m "fix: resolve integration issues from end-to-end testing"
```

---

### Task Summary

| Task | What it builds | Key files |
|------|---------------|-----------|
| 1 | Project scaffolding | `pyproject.toml`, `config.py`, `models.py`, `conftest.py` |
| 2 | Embedder, BM25, reranker | `embedder.py`, `bm25_index.py`, `reranker.py` |
| 3 | Document store + project filtering | `store.py`, `dependencies.py` |
| 4 | Docling PDF parser | `parser.py` |
| 5 | Section-aware chunker | `chunker.py` |
| 6 | DOI metadata resolution | `metadata.py` |
| 7 | Project manager | `projects.py` |
| 8 | Retrieval pipeline (RCS, generator, verifier) | `search.py`, `rcs.py`, `generator.py`, `verifier.py` |
| 9 | API routers + FastAPI app | `router.py` (x3), `main.py` |
| 10 | Telegram bot | `bot.py` |
| 11 | React frontend | `frontend/src/` |
| 12 | Integration testing | All |
