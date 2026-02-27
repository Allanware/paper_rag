from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

# Sentinel value stored in ChunkMetadata.projects for core-library papers.
# ChromaDB forbids empty arrays in metadata, so we use this marker instead.
CORE_MARKER = "__core__"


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
    projects: list[str]  # native list for ChromaDB; ["__core__"] for core papers
    paper_doi: str = ""  # DOI for unique identification
    paper_journal: str = ""  # journal name
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class SearchResult:
    """A retrieved chunk with metadata.

    After reranking, ``score`` holds the cross-encoder reranker score (float).
    Before reranking it holds the RRF fusion score from hybrid search.
    """
    text: str
    metadata: dict
    score: float



@dataclass
class QueryResponse:
    answer: str
    references: list[dict]


@dataclass
class IngestionRecord:
    doi: str
    paper_id: str
    status: str  # "success" | "failed" | "partial"
    chunk_count: int
    title: str
    filename: str
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
