from unittest.mock import patch, MagicMock
from backend.retrieval.generator import generate_answer
from backend.models import SearchResult


def test_generate_answer_includes_citations():
    results = [
        SearchResult(
            text="FLIM lifetime of free NADH is 0.4ns.",
            metadata={
                "paper_authors": "Smith et al., 2023",
                "section_path": "Methods",
                "paper_title": "FLIM Methods",
                "paper_id": "p1",
            },
            score=0.95,
        ),
    ]

    mock_response = MagicMock()
    mock_response.content = [MagicMock(text="FLIM lifetime of free NADH is 0.4ns [Smith et al., 2023].\n\nReferences:\n- Smith et al., 2023. FLIM Methods.")]

    with patch("backend.retrieval.generator.anthropic.Anthropic") as mock_cls:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        mock_cls.return_value = mock_client

        answer = generate_answer("What is the lifetime of free NADH?", results)

    assert "[Smith et al., 2023]" in answer


def test_generate_answer_empty_results():
    answer = generate_answer("What?", [])
    assert "No relevant evidence" in answer
