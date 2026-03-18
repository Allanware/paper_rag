from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.models import SearchResult
from backend.retrieval.router import QueryRequest, query


def _result(*, authors: str, title: str = "Paper", paper_id: str = "p1", score: float = 0.9) -> SearchResult:
    return SearchResult(
        text="Supporting evidence",
        metadata={
            "paper_id": paper_id,
            "paper_authors": authors,
            "paper_title": title,
            "section_path": "Body",
        },
        score=score,
    )


class TestQueryRegressions:
    def test_query_request_rejects_negative_top_k(self):
        """Negative top_k should be rejected at request-model validation."""
        with pytest.raises(ValidationError):
            QueryRequest(question="test?", top_k=-1)

    def test_query_request_rejects_excessive_top_k(self):
        """Huge top_k values should be rejected at request-model validation."""
        with pytest.raises(ValidationError):
            QueryRequest(question="test?", top_k=1_000_000)

    @pytest.mark.anyio
    async def test_query_verifier_failure_falls_back_to_unverified_answer(self):
        """Citation-verifier outages should not 500 the whole query pipeline."""
        result = _result(authors="Smith et al., 2022")
        answer = "Claim [Smith et al., 2022]\n\n## References\n\nSmith et al., 2022. Paper"

        with patch("backend.retrieval.router.retrieve", return_value=[result]), \
             patch("backend.retrieval.router.generate_answer", return_value=answer), \
             patch("backend.retrieval.router.self_feedback_loop", return_value=(answer, [result])), \
             patch("backend.retrieval.router.verify_citations", side_effect=RuntimeError("verifier down")):
            response = await query(
                QueryRequest(question="test?"),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert response["answer"].startswith("Claim [Smith et al., 2022]")
        assert len(response["references"]) == 1
        assert response["references"][0]["paper_id"] == "p1"

    @pytest.mark.anyio
    async def test_query_structured_references_normalize_and_vs_ampersand(self):
        """Structured references should match cited keys even when answer uses 'and' and metadata uses '&'."""
        result = _result(authors="Smith & Jones, 2022")
        answer = "Claim [Smith and Jones, 2022]\n\n## References\n\nSmith and Jones, 2022. Paper"

        with patch("backend.retrieval.router.retrieve", return_value=[result]), \
             patch("backend.retrieval.router.generate_answer", return_value=answer), \
             patch("backend.retrieval.router.self_feedback_loop", return_value=(answer, [result])), \
             patch("backend.retrieval.router.verify_citations", return_value=answer):
            response = await query(
                QueryRequest(question="test?"),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert len(response["references"]) == 1, response
        assert response["references"][0]["paper_id"] == "p1"
        assert response["references"][0]["citation_key"] == "Smith & Jones, 2022"

    @pytest.mark.anyio
    async def test_query_normalizes_malformed_citation_and_reference_format(self):
        """Malformed bracketed citations/titles should be normalized before structured references are built."""
        result = _result(authors="Pham et al., 2025", title="Label-free metabolic imaging...")
        answer = (
            "Claim [Pham et al., 2025 (Label-free metabolic imaging...)].\n\n"
            "## References\n\n"
            "[1] Pham et al., 2025 (Label-free metabolic imaging...)"
        )

        with patch("backend.retrieval.router.retrieve", return_value=[result]), \
             patch("backend.retrieval.router.generate_answer", return_value=answer), \
             patch("backend.retrieval.router.self_feedback_loop", return_value=(answer, [result])), \
             patch("backend.retrieval.router.verify_citations", return_value=answer):
            response = await query(
                QueryRequest(question="test?"),
                user={"sub": 1, "username": "admin", "is_admin": True},
            )

        assert "[Pham et al., 2025]" in response["answer"]
        assert "[1] Pham et al., 2025" not in response["answer"]
        assert len(response["references"]) == 1
        assert response["references"][0]["citation_key"] == "Pham et al., 2025"

    @pytest.mark.anyio
    async def test_query_generation_failure_returns_503(self):
        """Generation outages should surface as a useful service error, not a raw 500."""
        result = _result(authors="Smith et al., 2022")

        with patch("backend.retrieval.router.retrieve", return_value=[result]), \
             patch("backend.retrieval.router.generate_answer", side_effect=RuntimeError("provider down")):
            with pytest.raises(HTTPException) as exc_info:
                await query(
                    QueryRequest(question="test?"),
                    user={"sub": 1, "username": "admin", "is_admin": True},
                )

        assert exc_info.value.status_code == 503
        assert "configured LLM providers failed" in exc_info.value.detail
