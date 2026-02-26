from unittest.mock import patch, MagicMock
from backend.retrieval.feedback import _parse_feedback, _deduplicate_results, self_feedback_loop
from backend.models import SearchResult


def _make_result(paper_id: str, chunk_index: int, text: str = "chunk text", score: float = 0.5) -> SearchResult:
    return SearchResult(
        text=text,
        metadata={
            "paper_id": paper_id,
            "chunk_index": chunk_index,
            "paper_authors": f"Author, {2023}",
            "section_path": "Methods",
            "paper_title": "A Paper",
        },
        score=score,
    )


def test_parse_feedback_no_gaps():
    assert _parse_feedback("NO_GAPS") == []


def test_parse_feedback_returns_queries():
    response = "How does FLIM work?\nWhat is phasor analysis?\nNADH binding mechanisms"
    queries = _parse_feedback(response)
    assert len(queries) == 3
    assert queries[0] == "How does FLIM work?"


def test_parse_feedback_caps_at_three():
    response = "q1\nq2\nq3\nq4\nq5"
    assert len(_parse_feedback(response)) == 3


def test_parse_feedback_strips_blank_lines():
    response = "\n\nquery one\n\n"
    queries = _parse_feedback(response)
    assert queries == ["query one"]


def test_deduplicate_results_removes_duplicates():
    existing = [_make_result("p1", 0), _make_result("p1", 1)]
    new = [_make_result("p1", 0), _make_result("p2", 0)]  # p1::chunk0 is a dupe
    merged = _deduplicate_results(existing, new)
    assert len(merged) == 3
    # Original two plus p2::chunk0
    paper_ids = [(r.metadata["paper_id"], r.metadata["chunk_index"]) for r in merged]
    assert ("p2", 0) in paper_ids


def test_deduplicate_results_preserves_order():
    existing = [_make_result("p1", 0)]
    new = [_make_result("p2", 0)]
    merged = _deduplicate_results(existing, new)
    assert merged[0].metadata["paper_id"] == "p1"
    assert merged[1].metadata["paper_id"] == "p2"


def test_feedback_loop_zero_rounds():
    """With max_rounds=0, returns input unchanged."""
    results = [_make_result("p1", 0)]
    answer, out_results = self_feedback_loop(
        "question", "answer text", results, max_rounds=0,
    )
    assert answer == "answer text"
    assert out_results is results


def test_feedback_loop_stops_on_no_gaps():
    """If LLM says NO_GAPS, loop stops without re-retrieval."""
    results = [_make_result("p1", 0)]

    mock_response = MagicMock()
    mock_response.content = [MagicMock(text="NO_GAPS")]

    with patch("backend.retrieval.feedback.anthropic.Anthropic") as mock_cls:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        mock_cls.return_value = mock_client

        answer, out_results = self_feedback_loop(
            "question", "answer text", results, max_rounds=1,
        )

    assert answer == "answer text"
    assert out_results is results


def test_feedback_loop_retrieves_and_regenerates():
    """If LLM identifies gaps, loop retrieves new chunks and regenerates."""
    results = [_make_result("p1", 0)]

    # First call: feedback identifies a gap
    feedback_response = MagicMock()
    feedback_response.content = [MagicMock(text="What is phasor analysis?")]

    # Second call: generate_answer produces improved answer
    gen_response = MagicMock()
    gen_response.content = [MagicMock(text="Improved answer with phasor info.")]

    mock_client = MagicMock()
    mock_client.messages.create.side_effect = [feedback_response, gen_response]

    new_result = _make_result("p2", 0, text="Phasor analysis is...")

    with patch("backend.retrieval.feedback.anthropic.Anthropic") as mock_cls, \
         patch("backend.retrieval.feedback.retrieve", return_value=[new_result]) as mock_retrieve:
        mock_cls.return_value = mock_client

        answer, out_results = self_feedback_loop(
            "question", "original answer", results, max_rounds=1, feedback_top_k=5,
        )

    assert answer == "Improved answer with phasor info."
    assert len(out_results) == 2
    mock_retrieve.assert_called_once_with("What is phasor analysis?", top_k=5, project=None, core_only=False)
