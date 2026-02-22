from unittest.mock import patch, MagicMock
from backend.retrieval.generator import generate_answer
from backend.models import ContextualSummary


def test_generate_answer_includes_citations():
    summaries = [
        ContextualSummary(
            citation_key="Smith et al., 2023",
            section_path="Methods",
            summary="FLIM lifetime of free NADH is 0.4ns.",
            relevance_score=5,
            paper_title="FLIM Methods",
            paper_id="p1",
        ),
    ]

    mock_response = MagicMock()
    mock_response.content = [MagicMock(text="FLIM lifetime of free NADH is 0.4ns [Smith et al., 2023].\n\nReferences:\n- Smith et al., 2023. FLIM Methods.")]

    with patch("backend.retrieval.generator.anthropic.Anthropic") as mock_cls:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        mock_cls.return_value = mock_client

        answer = generate_answer("What is the lifetime of free NADH?", summaries)

    assert "[Smith et al., 2023]" in answer
