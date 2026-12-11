import torch
from sentence_transformers import CrossEncoder


class Reranker:
    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3"):
        half = {"dtype": torch.float16} if torch.cuda.is_available() else None  # see Embedder
        self._model = CrossEncoder(model_name, trust_remote_code=True, model_kwargs=half)

    def rerank(
        self, query: str, texts: list[str], top_k: int | None = None
    ) -> list[tuple[int, float]]:
        """Rerank texts by relevance to query.

        Returns list of (original_index, score) sorted by score descending.
        """
        if not texts:
            return []

        pairs = [[query, text] for text in texts]
        # Two workers share the few hundred MiB the local LLM leaves free: half the default batch halves the
        # scratch memory a rerank needs, and handing it back (as Embedder does) lets the other worker use it.
        scores = self._model.predict(pairs, batch_size=16)
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        indexed_scores = list(enumerate(scores))
        indexed_scores.sort(key=lambda x: x[1], reverse=True)

        if top_k is not None:
            indexed_scores = indexed_scores[:top_k]

        return [(idx, float(score)) for idx, score in indexed_scores]
