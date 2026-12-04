from __future__ import annotations

import logging
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import chromadb

from backend.ingestion.embedder import Embedder
from backend.models import CORE_MARKER, ChunkMetadata, SearchResult

if TYPE_CHECKING:
    from backend.ingestion.bm25_index import BM25Index

logger = logging.getLogger(__name__)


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
            try:
                self._bm25.add(ids, texts)
            except Exception as e:
                logger.error("BM25 add failed, rolling back ChromaDB upsert for %d chunks: %s", len(ids), e)
                try:
                    self._collection.delete(ids=ids)
                except Exception as rollback_err:
                    logger.critical(
                        "BM25 and ChromaDB rollback both failed. Indexes are diverged. "
                        "Run rebuild_bm25_index() to resync. Error: %s", rollback_err,
                    )
                raise
        return ids

    def search(
        self, query: str, top_k: int = 5, project: str | None = None,
        core_only: bool = False,
    ) -> list[SearchResult]:
        candidates_k = top_k * 3

        where_filter = None
        if core_only:
            where_filter = {"projects": {"$contains": CORE_MARKER}}
        elif project:
            # Project scope = core papers + project papers
            where_filter = {"$or": [
                {"projects": {"$contains": CORE_MARKER}},
                {"projects": {"$contains": project}},
            ]}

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
            if core_only:
                core_ids = {r[0] for r in vec_ranked}
                bm25_ranked = [(id_, s) for id_, s in bm25_ranked if id_ in core_ids or self._chunk_is_core(id_)]
            elif project:
                # Allow both core and project chunks for project scope
                vec_id_set = {r[0] for r in vec_ranked}
                bm25_ranked = [
                    (id_, s) for id_, s in bm25_ranked
                    if id_ in vec_id_set or self._chunk_in_project(id_, project) or self._chunk_is_core(id_)
                ]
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
                projs = meta.get("projects", [])
                if core_only and CORE_MARKER not in projs:
                    continue
                if project and CORE_MARKER not in projs and project not in projs:
                    continue
                out.append(SearchResult(text=text, metadata=meta, score=rrf_score))
        return out

    def _chunk_is_core(self, chunk_id: str) -> bool:
        try:
            result = self._collection.get(ids=[chunk_id], include=["metadatas"])
            if result["metadatas"]:
                return CORE_MARKER in result["metadatas"][0].get("projects", [])
        except Exception:
            pass
        return False

    def _chunk_in_project(self, chunk_id: str, project: str) -> bool:
        try:
            result = self._collection.get(ids=[chunk_id], include=["metadatas"])
            if result["metadatas"]:
                return project in result["metadatas"][0].get("projects", [])
        except Exception:
            pass
        return False

    def find_paper_by_doi(self, doi: str) -> dict | None:
        """Find a paper by DOI via ChromaDB metadata query."""
        if not doi:
            return None
        try:
            # Try exact match first, then lowercase for legacy mixed-case DOIs
            results = self._collection.get(
                where={"paper_doi": doi},
                include=["metadatas"],
            )
            if not results["ids"] and doi != doi.lower():
                results = self._collection.get(
                    where={"paper_doi": doi.lower()},
                    include=["metadatas"],
                )
            if results["ids"]:
                meta = results["metadatas"][0]
                return {
                    "paper_id": meta["paper_id"],
                    "paper_title": meta["paper_title"],
                    "paper_authors": meta["paper_authors"],
                    "paper_year": meta["paper_year"],
                    "paper_doi": meta.get("paper_doi", ""),
                    "paper_journal": meta.get("paper_journal", ""),
                    "projects": meta.get("projects", []),
                    "chunk_count": len(results["ids"]),
                }
        except Exception as e:
            logger.warning("find_paper_by_doi query failed for %s: %s", doi, e)
        return None

    def add_project_to_paper(self, paper_id: str, project: str) -> int:
        """Add a project to all chunks of a paper. Returns number of updated chunks."""
        results = self._collection.get(
            where={"paper_id": paper_id},
            include=["metadatas"],
        )
        if not results["ids"]:
            return 0
        update_ids = []
        update_metas = []
        for chunk_id, meta in zip(results["ids"], results["metadatas"]):
            projects = meta.get("projects", [])
            if project not in projects:
                new_meta = dict(meta)
                new_meta["projects"] = projects + [project]
                update_ids.append(chunk_id)
                update_metas.append(new_meta)
        if update_ids:
            for i in range(0, len(update_ids), 500):
                self._collection.update(
                    ids=update_ids[i:i + 500],
                    metadatas=update_metas[i:i + 500],
                )
        return len(update_ids)

    def remove_project_from_paper(self, paper_id: str, project: str) -> int:
        """Remove a project from all chunks of a paper. Returns number of updated chunks."""
        results = self._collection.get(
            where={"paper_id": paper_id},
            include=["metadatas"],
        )
        if not results["ids"]:
            return 0
        update_ids = []
        update_metas = []
        for chunk_id, meta in zip(results["ids"], results["metadatas"]):
            projects = meta.get("projects", [])
            if project in projects:
                new_meta = dict(meta)
                new_meta["projects"] = [p for p in projects if p != project]
                update_ids.append(chunk_id)
                update_metas.append(new_meta)
        if update_ids:
            for i in range(0, len(update_ids), 500):
                self._collection.update(
                    ids=update_ids[i:i + 500],
                    metadatas=update_metas[i:i + 500],
                )
        return len(update_ids)

    def move_paper_to_core(self, paper_id: str) -> int:
        """Replace all project associations with core marker. Returns number of updated chunks."""
        results = self._collection.get(
            where={"paper_id": paper_id},
            include=["metadatas"],
        )
        if not results["ids"]:
            return 0
        update_ids = []
        update_metas = []
        for chunk_id, meta in zip(results["ids"], results["metadatas"]):
            new_meta = dict(meta)
            new_meta["projects"] = [CORE_MARKER]
            update_ids.append(chunk_id)
            update_metas.append(new_meta)
        if update_ids:
            for i in range(0, len(update_ids), 500):
                self._collection.update(
                    ids=update_ids[i:i + 500],
                    metadatas=update_metas[i:i + 500],
                )
        return len(update_ids)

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
                    "paper_doi": m.get("paper_doi", ""),
                    "paper_journal": m.get("paper_journal", ""),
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
                try:
                    self._bm25.delete_by_prefix(f"{paper_id}::")
                except Exception as e:
                    logger.error(
                        "BM25 delete failed after ChromaDB delete for paper %s. "
                        "Run rebuild_bm25_index() to resync. Error: %s", paper_id, e,
                    )
        return len(ids)

    def rebuild_bm25_index(self):
        if self._bm25 is None:
            return
        all_data = self._collection.get(include=["documents"])
        self._bm25.replace_all(
            all_data["ids"] or [],
            all_data["documents"] or [],
        )


class FigureStore(DocumentStore):
    """Figure library index: the papers' hybrid search over its own collection (see get_figure_store)."""
    COLLECTION_NAME = "figures"

    def has_paper(self, paper_id: str) -> bool:
        return bool(self._collection.get(where={"paper_id": paper_id}, limit=1, include=[])["ids"])

    def list_all(self) -> list[dict]:
        return self._collection.get(include=["metadatas"])["metadatas"] or []
