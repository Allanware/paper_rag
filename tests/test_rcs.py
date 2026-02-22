from unittest.mock import patch, MagicMock
from backend.retrieval.rcs import contextual_summarize
from backend.models import SearchResult


def test_rcs_filters_low_relevance():
    results = [
        SearchResult(text="FLIM data", metadata={"paper_authors": "Smith et al., 2023", "section_path": "Methods", "paper_title": "FLIM Paper", "paper_id": "p1"}, score=0.9),
        SearchResult(text="Unrelated", metadata={"paper_authors": "Doe et al., 2024", "section_path": "Intro", "paper_title": "Other Paper", "paper_id": "p2"}, score=0.3),
    ]

    mock_response = MagicMock()
    mock_response.content = [MagicMock(text="")]
    responses = [
        MagicMock(content=[MagicMock(text="1. Relevance: 5\n2. Summary: FLIM data shows lifetime values.\n3. Citation key: Smith et al., 2023")]),
        MagicMock(content=[MagicMock(text="1. Relevance: 1\n2. Summary: Not relevant.\n3. Citation key: Doe et al., 2024")]),
    ]

    with patch("backend.retrieval.rcs.anthropic.Anthropic") as mock_cls:
        mock_client = MagicMock()
        mock_client.messages.create.side_effect = responses
        mock_cls.return_value = mock_client

        summaries = contextual_summarize("What are FLIM lifetime values?", results, relevance_threshold=3)

    assert len(summaries) == 1
    assert summaries[0].citation_key == "Smith et al., 2023"
