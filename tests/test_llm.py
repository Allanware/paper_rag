from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import pytest

import backend.config
from backend.llm import GeminiTruncationError, generate_text


def _gemini_ok_response(text: str) -> MagicMock:
    mock = MagicMock()
    mock.raise_for_status.return_value = None
    mock.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": text}]}}]
    }
    return mock


def test_generate_text_falls_back_to_gemini_when_anthropic_fails():
    with patch.object(backend.config.settings, "llm_provider", "anthropic"), \
         patch.object(backend.config.settings, "anthropic_api_key", "ant-key"), \
         patch.object(backend.config.settings, "gemini_api_key", "gem-key"), \
         patch.object(backend.config.settings, "gemini_base_url", "https://example.test/v1beta"), \
         patch.object(backend.config.settings, "gemini_model", "gemini-3-flash-preview"), \
         patch.object(backend.config.settings, "gemini_generation_thinking_level", "high"), \
         patch("backend.llm._call_anthropic", side_effect=RuntimeError("expired")), \
         patch("backend.llm.httpx.Client") as mock_httpx_client:
        mock_http = MagicMock()
        mock_http.post.return_value = _gemini_ok_response("Fallback answer")
        mock_httpx_client.return_value.__enter__.return_value = mock_http

        answer = generate_text(
            prompt="hello",
            system_prompt="system",
            max_tokens=128,
            temperature=0.1,
        )

    assert answer == "Fallback answer"
    post_kwargs = mock_http.post.call_args.kwargs
    assert post_kwargs["headers"]["x-goog-api-key"] == "gem-key"
    assert post_kwargs["json"]["system_instruction"]["parts"][0]["text"] == "system"
    assert post_kwargs["json"]["generationConfig"]["maxOutputTokens"] == 128
    assert post_kwargs["json"]["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "high"


def test_generate_text_gemini_provider_skips_anthropic():
    """When LLM_PROVIDER=gemini, Anthropic is never attempted."""
    with patch.object(backend.config.settings, "llm_provider", "gemini"), \
         patch.object(backend.config.settings, "anthropic_api_key", "ant-key"), \
         patch.object(backend.config.settings, "gemini_api_key", "gem-key"), \
         patch.object(backend.config.settings, "gemini_base_url", "https://example.test/v1beta"), \
         patch.object(backend.config.settings, "gemini_model", "gemini-3-flash-preview"), \
         patch.object(backend.config.settings, "gemini_generation_thinking_level", "high"), \
         patch("backend.llm._call_anthropic") as mock_anthropic, \
         patch("backend.llm.httpx.Client") as mock_httpx_client:
        mock_http = MagicMock()
        mock_http.post.return_value = _gemini_ok_response("Gemini direct")
        mock_httpx_client.return_value.__enter__.return_value = mock_http

        answer = generate_text(prompt="hello", max_tokens=128, temperature=0.1)

    assert answer == "Gemini direct"
    mock_anthropic.assert_not_called()
    post_url = mock_http.post.call_args.args[0]
    assert "gemini-3-flash-preview" in post_url


def test_generate_text_role_selects_verifier_model():
    """role='verification' picks the verifier Gemini model, not the default."""
    with patch.object(backend.config.settings, "llm_provider", "gemini"), \
         patch.object(backend.config.settings, "gemini_api_key", "gem-key"), \
         patch.object(backend.config.settings, "gemini_base_url", "https://example.test/v1beta"), \
         patch.object(backend.config.settings, "gemini_model", "gemini-3-flash-preview"), \
         patch.object(backend.config.settings, "gemini_verifier_model", "gemini-verifier-model"), \
         patch.object(backend.config.settings, "gemini_verifier_thinking_level", "minimal"), \
         patch("backend.llm.httpx.Client") as mock_httpx_client:
        mock_http = MagicMock()
        mock_http.post.return_value = _gemini_ok_response("verified")
        mock_httpx_client.return_value.__enter__.return_value = mock_http

        generate_text(prompt="hello", role="verification", max_tokens=32, temperature=0.1)

    post_url = mock_http.post.call_args.args[0]
    assert "gemini-verifier-model" in post_url
    thinking = mock_http.post.call_args.kwargs["json"]["generationConfig"]["thinkingConfig"]["thinkingLevel"]
    assert thinking == "minimal"


def test_generate_text_gemini_provider_raises_without_key():
    with patch.object(backend.config.settings, "llm_provider", "gemini"), \
         patch.object(backend.config.settings, "gemini_api_key", ""):
        with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
            generate_text(prompt="hello", max_tokens=32, temperature=0.1)


def test_generate_text_raises_when_no_provider_configured():
    with patch.object(backend.config.settings, "llm_provider", "anthropic"), \
         patch.object(backend.config.settings, "anthropic_api_key", ""), \
         patch.object(backend.config.settings, "anthropic_auth_token", ""), \
         patch.object(backend.config.settings, "gemini_api_key", ""):
        with pytest.raises(RuntimeError, match="No LLM credentials configured"):
            generate_text(prompt="hello", max_tokens=32, temperature=0.1)


def test_generate_text_raises_gemini_http_errors():
    response = httpx.Response(503, request=httpx.Request("POST", "https://example.test"))

    with patch.object(backend.config.settings, "llm_provider", "gemini"), \
         patch.object(backend.config.settings, "gemini_api_key", "gem-key"), \
         patch.object(backend.config.settings, "gemini_base_url", "https://example.test/v1beta"), \
         patch.object(backend.config.settings, "gemini_model", "gemini-3-flash-preview"), \
         patch("backend.llm.httpx.Client") as mock_httpx_client:
        mock_http = MagicMock()
        mock_http.post.return_value.raise_for_status.side_effect = httpx.HTTPStatusError(
            "boom", request=response.request, response=response,
        )
        mock_httpx_client.return_value.__enter__.return_value = mock_http

        with pytest.raises(httpx.HTTPStatusError):
            generate_text(prompt="hello", max_tokens=32, temperature=0.1)


def test_generate_text_raises_on_gemini_max_tokens_finish_reason():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {
        "candidates": [{
            "finishReason": "MAX_TOKENS",
            "finishMessage": "Reached configured output cap",
            "content": {"parts": [{"text": "Partial answer"}]},
        }],
        "usageMetadata": {"totalTokenCount": 999},
    }

    with patch.object(backend.config.settings, "llm_provider", "gemini"), \
         patch.object(backend.config.settings, "gemini_api_key", "gem-key"), \
         patch.object(backend.config.settings, "gemini_base_url", "https://example.test/v1beta"), \
         patch.object(backend.config.settings, "gemini_model", "gemini-3-flash-preview"), \
         patch.object(backend.config.settings, "gemini_generation_thinking_level", "high"), \
         patch("backend.llm.httpx.Client") as mock_httpx_client:
        mock_http = MagicMock()
        mock_http.post.return_value = mock_response
        mock_httpx_client.return_value.__enter__.return_value = mock_http

        with pytest.raises(GeminiTruncationError, match="MAX_TOKENS"):
            generate_text(prompt="hello", max_tokens=32, temperature=0.1)
