from backend.ingestion.embedder import Embedder


def test_embed_returns_vectors():
    embedder = Embedder(model_name="sentence-transformers/all-MiniLM-L6-v2")
    vecs = embedder.embed(["hello world"])
    assert len(vecs) == 1
    assert len(vecs[0]) > 0


def test_embed_dimension():
    embedder = Embedder(model_name="sentence-transformers/all-MiniLM-L6-v2")
    assert embedder.dimension > 0
