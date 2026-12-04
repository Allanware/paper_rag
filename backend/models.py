from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Union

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


# ---------------------------------------------------------------------------
# Paper scope types — replace ambiguous (project: str | None, core: bool)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CoreScope:
    """Paper targets the core library."""


@dataclass(frozen=True)
class ProjectScope:
    """Paper targets a specific project."""
    name: str


PaperScope = Union[CoreScope, ProjectScope]


# ---------------------------------------------------------------------------
# Ingestion result types — replace untyped dicts from _ingest_pdf
# ---------------------------------------------------------------------------

@dataclass
class IngestResult:
    """A brand-new paper was successfully ingested."""
    paper_id: str
    title: str
    authors: list[str]
    year: int
    doi: str | None
    journal: str
    chunks: int
    warnings: list[str] = field(default_factory=list)

    def _serialize(self) -> dict:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "authors": self.authors,
            "year": self.year,
            "doi": self.doi,
            "journal": self.journal,
            "chunks": self.chunks,
            "warnings": self.warnings,
        }


@dataclass
class DuplicateResult:
    """Paper already exists at the target location."""
    paper_id: str | None
    title: str
    chunks: int
    message: str
    duplicate_location: str = ""
    duplicate_projects: list[str] = field(default_factory=list)

    def _serialize(self) -> dict:
        d: dict = {
            "paper_id": self.paper_id,
            "title": self.title,
            "chunks": self.chunks,
            "duplicate": True,
            "message": self.message,
        }
        if self.duplicate_location:
            d["duplicate_location"] = self.duplicate_location
        if self.duplicate_projects:
            d["duplicate_projects"] = self.duplicate_projects
        return d


@dataclass
class SharedResult:
    """Existing paper was shared to a new project (no re-ingestion)."""
    paper_id: str
    title: str
    chunks: int
    doi: str
    authors: str
    year: int
    journal: str
    message: str

    def _serialize(self) -> dict:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "chunks": self.chunks,
            "doi": self.doi,
            "authors": self.authors,
            "year": self.year,
            "journal": self.journal,
            "shared": True,
            "message": self.message,
        }


@dataclass
class MovedToCoreResult:
    """Paper was moved from project(s) to core library."""
    paper_id: str
    title: str
    chunks: int
    doi: str
    authors: str
    year: int
    journal: str
    previous_projects: list[str]
    message: str

    def _serialize(self) -> dict:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "chunks": self.chunks,
            "doi": self.doi,
            "authors": self.authors,
            "year": self.year,
            "journal": self.journal,
            "moved_to_core": True,
            "previous_projects": self.previous_projects,
            "message": self.message,
        }


@dataclass
class IngestionError:
    """Ingestion failed at some stage."""
    paper_id: str | None
    title: str
    doi: str | None = None
    chunks: int = 0
    error: str = ""
    warnings: list[str] = field(default_factory=list)

    def _serialize(self) -> dict:
        d: dict = {
            "paper_id": self.paper_id,
            "title": self.title,
            "chunks": self.chunks,
        }
        if self.error:
            d["error"] = self.error
        if self.warnings:
            d["warnings"] = self.warnings
        if self.doi:
            d["doi"] = self.doi
        return d


IngestionOutcome = Union[
    IngestResult, DuplicateResult, SharedResult, MovedToCoreResult, IngestionError
]


# ---------------------------------------------------------------------------
# Delete result types
# ---------------------------------------------------------------------------

@dataclass
class DeleteResult:
    """Paper was fully deleted from all stores."""
    paper_id: str
    deleted_chunks: int
    warnings: list[str] = field(default_factory=list)

    def _serialize(self) -> dict:
        d: dict = {"paper_id": self.paper_id, "deleted_chunks": self.deleted_chunks}
        if self.warnings:
            d["warnings"] = self.warnings
        return d


@dataclass
class ScopedRemoveResult:
    """Paper was removed from one project (still exists elsewhere)."""
    paper_id: str
    removed_from: str

    def _serialize(self) -> dict:
        return {"paper_id": self.paper_id, "removed_from": self.removed_from}


DeleteOutcome = Union[DeleteResult, ScopedRemoveResult]


@dataclass
class FigureMeta:
    """One figure or table in the figure library (stored as Chroma metadata)."""
    paper_id: str          # the paper's DOI; keys figure ids and FigureStore.delete_paper()
    chunk_index: int       # order of the figure within its paper
    kind: str              # "figure" | "table"
    label: str             # e.g. "Figure 3", "Supplementary Table 1"
    caption: str
    citing: str            # body paragraphs that cite the figure, blank-line separated
    section: str
    page: int
    image: str             # path under <figures_dir>/images
    thumb: str
    paper_title: str
    paper_authors: str
    paper_year: int
    paper_journal: str
