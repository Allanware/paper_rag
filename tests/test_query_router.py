"""Tests for backend.retrieval.router helper functions."""

from backend.models import SearchResult
from backend.retrieval.router import (
    _build_score_map,
    _inject_scores,
    _normalize_key,
)


# --- _normalize_key ---


def test_normalize_and_to_ampersand():
    assert _normalize_key("Smith and Jones, 2022") == "Smith & Jones, 2022"


def test_normalize_already_ampersand():
    assert _normalize_key("Smith & Jones, 2022") == "Smith & Jones, 2022"


def test_normalize_extra_whitespace():
    assert _normalize_key("Smith  et al.,  2023") == "Smith et al., 2023"


def test_normalize_strips():
    assert _normalize_key("  Smith et al., 2023  ") == "Smith et al., 2023"


# --- _build_score_map ---


def _result(authors: str, score: float) -> SearchResult:
    return SearchResult(text="...", metadata={"paper_authors": authors}, score=score)


def test_score_map_best_per_key():
    results = [_result("Smith et al., 2023", 0.5), _result("Smith et al., 2023", 0.9)]
    m = _build_score_map(results)
    assert m["Smith et al., 2023"] == 0.9


def test_score_map_multiple_keys():
    results = [_result("A, 2020", 0.8), _result("B, 2021", 0.6)]
    m = _build_score_map(results)
    assert m["A, 2020"] == 0.8
    assert m["B, 2021"] == 0.6


def test_score_map_skips_empty_authors():
    results = [_result("", 0.5)]
    assert _build_score_map(results) == {}


# --- _inject_scores ---


def test_inject_h2_references():
    answer = "Body text.\n\n## References\n\n- Smith et al., 2023. Title"
    score_map = {"Smith et al., 2023": 0.85}
    out = _inject_scores(answer, score_map)
    assert "(relevance: 0.85)" in out
    assert "Body text." in out


def test_inject_h3_references():
    answer = "Body.\n\n### References\n\n- Doe, 2020. Title"
    score_map = {"Doe, 2020": 0.72}
    out = _inject_scores(answer, score_map)
    assert "(relevance: 0.72)" in out


def test_inject_bold_references():
    answer = "Body.\n\n**References**\n\n- A, 2020. T"
    score_map = {"A, 2020": 0.60}
    out = _inject_scores(answer, score_map)
    assert "(relevance: 0.60)" in out


def test_inject_no_references_section():
    answer = "Just a body with no references heading."
    out = _inject_scores(answer, {"A, 2020": 0.5})
    assert out == answer


def test_inject_unmatched_key_unchanged():
    answer = "Body.\n\n## References\n\n- Smith et al., 2023. Title"
    score_map = {"Other, 2020": 0.9}
    out = _inject_scores(answer, score_map)
    assert "(relevance:" not in out


def test_inject_multiple_entries():
    answer = (
        "Body.\n\n## References\n\n"
        "- Smith et al., 2023. Title A\n"
        "- Doe, 2020. Title B"
    )
    score_map = {"Smith et al., 2023": 0.85, "Doe, 2020": 0.70}
    out = _inject_scores(answer, score_map)
    assert "(relevance: 0.85)" in out
    assert "(relevance: 0.70)" in out


def test_inject_and_vs_ampersand():
    """Score map uses '&' (from metadata), references text uses 'and'."""
    answer = "Body.\n\n## References\n\n- Smith and Jones, 2022. Title"
    score_map = {"Smith & Jones, 2022": 0.77}
    out = _inject_scores(answer, score_map)
    assert "(relevance: 0.77)" in out
