from __future__ import annotations

import logging

import backend.config
from backend.auth.database import AuthDB
from backend.ingestion.bm25_index import BM25Index
from backend.ingestion.catalog import PaperCatalog
from backend.ingestion.embedder import Embedder
from backend.ingestion.ingestion_log import IngestionLog
from backend.ingestion.reranker import Reranker
from backend.ingestion.store import DocumentStore, FigureStore
from backend.management.projects import ProjectManager
from backend.metadata_db import MetadataDB
from backend.paper_service import PaperService
from backend.project_service import ProjectLifecycleService

logger = logging.getLogger(__name__)

_auth_db: AuthDB | None = None
_metadata_db: MetadataDB | None = None
_embedder: Embedder | None = None
_store: DocumentStore | None = None
_figure_store: FigureStore | None = None
_bm25_index: BM25Index | None = None
_reranker: Reranker | None = None
_reranker_failed: bool = False
_ingestion_log: IngestionLog | None = None
_catalog: PaperCatalog | None = None
_project_manager: ProjectManager | None = None


def get_auth_db() -> AuthDB:
    global _auth_db
    if _auth_db is None:
        _auth_db = AuthDB(backend.config.settings.users_db_path)
    return _auth_db


def get_metadata_db() -> MetadataDB:
    global _metadata_db
    if _metadata_db is None:
        _metadata_db = MetadataDB(backend.config.settings.metadata_db_path)
    return _metadata_db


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


def get_figure_store() -> FigureStore:
    global _figure_store
    if _figure_store is None:
        fig_dir = backend.config.settings.figures_dir
        fig_dir.mkdir(parents=True, exist_ok=True)
        bm25 = BM25Index(persist_path=fig_dir / "bm25_index.json")
        _figure_store = FigureStore(chroma_dir=fig_dir / "chroma", embedder=get_embedder(), bm25_index=bm25)
        if not bm25._ids:
            _figure_store.rebuild_bm25_index()
    return _figure_store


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


def get_ingestion_log() -> IngestionLog:
    global _ingestion_log
    if _ingestion_log is None:
        _ingestion_log = IngestionLog(get_metadata_db())
    return _ingestion_log


def get_catalog() -> PaperCatalog:
    global _catalog
    if _catalog is None:
        _catalog = PaperCatalog(get_metadata_db())
    return _catalog


def get_project_manager() -> ProjectManager:
    global _project_manager
    if _project_manager is None:
        _project_manager = ProjectManager(backend.config.settings.projects_dir, get_metadata_db())
    return _project_manager


def get_paper_service() -> PaperService:
    return PaperService(
        store=get_store(),
        log=get_ingestion_log(),
        catalog=get_catalog(),
        pm=get_project_manager(),
        auth_db=get_auth_db(),
    )


def get_project_service() -> ProjectLifecycleService:
    return ProjectLifecycleService(
        db=get_auth_db(),
        pm=get_project_manager(),
        paper_service=get_paper_service(),
    )


def reset():
    global _auth_db, _metadata_db, _embedder, _store, _figure_store, _bm25_index, _reranker, _reranker_failed, _ingestion_log, _catalog, _project_manager
    _auth_db = None
    _metadata_db = None
    _embedder = None
    _store = None
    _figure_store = None
    _bm25_index = None
    _reranker = None
    _reranker_failed = False
    _ingestion_log = None
    _catalog = None
    _project_manager = None

    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass
