from unittest.mock import patch
from backend.retrieval.verifier import verify_citations
from backend.models import SearchResult


def test_verify_removes_unsupported_citation():
    results = [
        SearchResult(
            text="FLIM lifetime is 0.4ns.",
            metadata={
                "paper_authors": "Smith et al., 2023",
                "section_path": "Methods",
                "paper_title": "FLIM Methods",
                "paper_id": "p1",
            },
            score=0.95,
        ),
    ]
    answer = "FLIM lifetime is 0.4ns [Smith et al., 2023]. Also, something else [Fake et al., 2020]."

    with patch(
        "backend.retrieval.verifier.generate_text",
        return_value="FLIM lifetime is 0.4ns [Smith et al., 2023].\n\nReferences:\n- Smith et al., 2023. FLIM Methods.",
    ):
        verified = verify_citations(answer, results)

    assert "[Fake et al., 2020]" not in verified
    assert "[Smith et al., 2023]" in verified


def test_verify_empty_results_returns_answer():
    answer = "Some answer text."
    assert verify_citations(answer, []) == answer
