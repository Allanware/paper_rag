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
