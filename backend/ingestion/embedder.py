import logging

from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)


class Embedder:
    def __init__(self, model_name: str = "BAAI/bge-m3"):
        self._model = SentenceTransformer(model_name)

    def embed(self, texts: list[str], batch_size: int = 64) -> list[list[float]]:
        try:
            embeddings = self._model.encode(texts, normalize_embeddings=True, batch_size=batch_size)
        except RuntimeError:
            # MPS OOM — retry on CPU with smaller batches
            logger.warning("MPS embed failed, falling back to CPU for %d texts", len(texts))
            device = self._model.device
            self._model.to("cpu")
            embeddings = self._model.encode(texts, normalize_embeddings=True, batch_size=32)
            self._model.to(device)
        return embeddings.tolist()

    @property
    def dimension(self) -> int:
        return self._model.get_sentence_embedding_dimension()
