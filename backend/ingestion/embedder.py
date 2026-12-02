import logging
import os

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

import torch
from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)


class Embedder:
    def __init__(self, model_name: str = "BAAI/bge-m3"):
        # fp16 on GPU: embedder+reranker drop from 5.4 to 3.4 GiB per worker, leaving VRAM for the
        # local LLM (Strata); top-15 retrieval was unchanged on 11 of 12 benchmark questions.
        half = {"dtype": torch.float16} if torch.cuda.is_available() else None
        self._model = SentenceTransformer(model_name, model_kwargs=half)

    def embed(self, texts: list[str], batch_size: int = 16) -> list[list[float]]:
        all_embeddings = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i:i + batch_size]
            emb = self._model.encode(batch, normalize_embeddings=True, batch_size=batch_size)
            all_embeddings.extend(emb.tolist())
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        return all_embeddings

    @property
    def dimension(self) -> int:
        return self._model.get_sentence_embedding_dimension()
