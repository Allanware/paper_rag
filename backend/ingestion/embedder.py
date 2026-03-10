from sentence_transformers import SentenceTransformer


class Embedder:
    def __init__(self, model_name: str = "BAAI/bge-m3"):
        self._model = SentenceTransformer(model_name, device="cpu")

    def embed(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        embeddings = self._model.encode(texts, normalize_embeddings=True, batch_size=batch_size)
        return embeddings.tolist()

    @property
    def dimension(self) -> int:
        return self._model.get_sentence_embedding_dimension()
