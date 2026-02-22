import json
import re
from pathlib import Path

from rank_bm25 import BM25Okapi


def _tokenize(text: str) -> list[str]:
    """Simple whitespace + lowercase tokenizer."""
    return re.findall(r"\w+", text.lower())


class BM25Index:
    """In-memory BM25 index with JSON persistence and incremental updates."""

    def __init__(self, persist_path: Path | None = None):
        self._persist_path = persist_path
        self._ids: list[str] = []
        self._docs: list[str] = []
        self._tokenized: list[list[str]] = []
        self._bm25: BM25Okapi | None = None

        if persist_path and persist_path.exists():
            self._load()

    def _rebuild_bm25(self):
        if self._tokenized:
            self._bm25 = BM25Okapi(self._tokenized)
        else:
            self._bm25 = None

    def add(self, ids: list[str], texts: list[str]):
        """Add documents to the index. Handles upserts (existing IDs replaced)."""
        existing = set(ids) & set(self._ids)
        if existing:
            self._remove_ids(existing)

        for doc_id, text in zip(ids, texts):
            self._ids.append(doc_id)
            self._docs.append(text)
            self._tokenized.append(_tokenize(text))

        self._rebuild_bm25()
        self._save()

    def delete_by_prefix(self, prefix: str):
        """Delete all documents whose ID starts with prefix."""
        to_remove = {id_ for id_ in self._ids if id_.startswith(prefix)}
        if to_remove:
            self._remove_ids(to_remove)
            self._rebuild_bm25()
            self._save()

    def _remove_ids(self, ids_to_remove: set[str]):
        keep = [
            (i, d, t)
            for i, d, t in zip(self._ids, self._docs, self._tokenized)
            if i not in ids_to_remove
        ]
        if keep:
            self._ids, self._docs, self._tokenized = [list(x) for x in zip(*keep)]
        else:
            self._ids, self._docs, self._tokenized = [], [], []

    def search(self, query: str, top_k: int = 10) -> list[tuple[str, float]]:
        """Return list of (doc_id, score) sorted by BM25 score descending."""
        if not self._bm25 or not self._ids:
            return []

        tokenized_query = _tokenize(query)
        scores = self._bm25.get_scores(tokenized_query)

        scored = [(self._ids[i], float(scores[i])) for i in range(len(self._ids))]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]

    def _save(self):
        if not self._persist_path:
            return
        self._persist_path.parent.mkdir(parents=True, exist_ok=True)
        data = {"ids": self._ids, "docs": self._docs}
        self._persist_path.write_text(json.dumps(data))

    def _load(self):
        data = json.loads(self._persist_path.read_text())
        self._ids = data["ids"]
        self._docs = data["docs"]
        self._tokenized = [_tokenize(d) for d in self._docs]
        self._rebuild_bm25()
