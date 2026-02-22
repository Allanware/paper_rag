from unittest.mock import MagicMock, patch


def test_reranker_returns_sorted():
    with patch("backend.ingestion.reranker.CrossEncoder") as mock_ce:
        mock_ce.return_value.predict.return_value = [0.1, 0.9, 0.5]
        from backend.ingestion.reranker import Reranker
        r = Reranker.__new__(Reranker)
        r._model = mock_ce.return_value
        results = r.rerank("query", ["a", "b", "c"], top_k=2)
        assert results[0][0] == 1  # "b" has highest score
        assert results[1][0] == 2  # "c" second
        assert len(results) == 2
