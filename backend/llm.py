from __future__ import annotations

import logging
from typing import Any

import httpx

import backend.config

logger = logging.getLogger(__name__)


class GeminiTruncationError(RuntimeError):
    """Raised when Gemini stops at the configured output cap."""


def _extract_anthropic_text(response: Any) -> str:
    texts = [
        block.text
        for block in getattr(response, "content", [])
        if getattr(block, "text", "")
    ]
    if texts:
        return "".join(texts)
    raise RuntimeError("Anthropic returned no text content.")


def _extract_gemini_text(payload: dict[str, Any]) -> str:
    candidates = payload.get("candidates", [])
    finish_reason = None
    finish_message = None
    if candidates:
        finish_reason = candidates[0].get("finishReason")
        finish_message = candidates[0].get("finishMessage")

    texts: list[str] = []
    for candidate in candidates:
        content = candidate.get("content") or {}
        for part in content.get("parts", []):
            text = part.get("text", "")
            if text:
                texts.append(text)

    if texts:
        if finish_reason == "MAX_TOKENS":
            raise GeminiTruncationError(
                "Gemini response was truncated at MAX_TOKENS. "
                f"finishMessage={finish_message or 'none'} "
                f"usageMetadata={payload.get('usageMetadata')}"
            )
        return "".join(texts)

    prompt_feedback = payload.get("promptFeedback") or {}
    if prompt_feedback:
        raise RuntimeError(f"Gemini returned no text content: {prompt_feedback}")
    raise RuntimeError("Gemini returned no text content.")


def _call_anthropic(
    *,
    prompt: str,
    model: str,
    system_prompt: str | None,
    max_tokens: int,
    temperature: float,
) -> str:
    settings = backend.config.settings
    client = settings.get_anthropic_client()

    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system_prompt:
        kwargs["system"] = system_prompt

    response = client.messages.create(**kwargs)
    return _extract_anthropic_text(response)


def _call_gemini(
    *,
    prompt: str,
    model: str,
    system_prompt: str | None,
    max_tokens: int,
    temperature: float,
    thinking_level: str,
) -> str:
    settings = backend.config.settings
    url = f"{settings.gemini_base_url.rstrip('/')}/models/{model}:generateContent"
    payload: dict[str, Any] = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt}],
            }
        ],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
            "thinkingConfig": {
                "thinkingLevel": thinking_level,
            },
        },
    }
    if system_prompt:
        payload["system_instruction"] = {
            "parts": [{"text": system_prompt}],
        }

    with httpx.Client(timeout=60.0) as client:
        response = client.post(
            url,
            headers={
                "x-goog-api-key": settings.gemini_api_key,
                "Content-Type": "application/json",
            },
            json=payload,
        )
        response.raise_for_status()

    return _extract_gemini_text(response.json())


def generate_text(
    *,
    prompt: str,
    model: str,
    system_prompt: str | None = None,
    max_tokens: int,
    temperature: float,
    gemini_thinking_level: str | None = None,
) -> str:
    """Generate text using the configured LLM provider.

    ``model`` is the model name for the active provider (use
    ``settings.active_llm_model`` or ``settings.active_verifier_model``).

    When ``llm_provider`` is ``"gemini"``, calls Gemini directly.
    When ``"anthropic"``, calls Anthropic first and falls back to Gemini
    on failure (using ``settings.gemini_model`` as the fallback).
    """
    settings = backend.config.settings
    thinking = gemini_thinking_level or settings.gemini_generation_thinking_level

    if settings.llm_provider == "gemini":
        if not settings.has_gemini_credentials:
            raise RuntimeError(
                "LLM_PROVIDER is 'gemini' but GEMINI_API_KEY is not set."
            )
        return _call_gemini(
            prompt=prompt,
            model=model,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking_level=thinking,
        )

    # Provider is "anthropic" (default)
    if settings.has_anthropic_credentials:
        try:
            return _call_anthropic(
                prompt=prompt,
                model=model,
                system_prompt=system_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception:
            if not settings.has_gemini_credentials:
                raise
            logger.warning(
                "Anthropic request failed for %s; falling back to Gemini model %s.",
                model,
                settings.gemini_model,
                exc_info=True,
            )

    if not settings.has_gemini_credentials:
        raise RuntimeError(
            "No LLM credentials configured. Set ANTHROPIC_* or GEMINI_API_KEY."
        )

    return _call_gemini(
        prompt=prompt,
        model=settings.gemini_model,
        system_prompt=system_prompt,
        max_tokens=max_tokens,
        temperature=temperature,
        thinking_level=thinking,
    )
