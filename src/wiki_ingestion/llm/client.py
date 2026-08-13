"""LLM access.

Three providers, one interface:

* ``anthropic``          — Claude via the official SDK (default).
* ``openai_compatible``  — any OpenAI-shaped gateway (LiteLLM, vLLM, Ollama).
  This is the path for air-gapped deployments where the wiki has to be built
  without anything leaving the intranet.
* ``null``               — no model at all; ingestion falls back to heuristic
  extraction so the pipeline is runnable and testable offline.

Note on embeddings: Anthropic does not serve an embeddings endpoint. The schema
keeps ``embedding`` columns so hybrid search is available, but the POC ranks on
BM25/lexical only and leaves the vectors NULL. Plug your own embedder in via
``EmbeddingClient`` when you pick one (nv-embed, bge-m3, ... on the LiteLLM
gateway is the natural fit for the air-gapped case).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from ..config import Settings, get_settings


class LLMError(RuntimeError):
    pass


class LLMRefusal(LLMError):
    """The model declined the request (``stop_reason == "refusal"``)."""


class LLMClient(Protocol):
    model: str

    def complete(self, prompt: str, system: str | None = None,
                 max_tokens: int | None = None) -> str: ...


@dataclass
class NullLLM:
    """No model. Callers must handle an empty return by falling back."""

    model: str = "null"

    def complete(self, prompt: str, system: str | None = None,
                 max_tokens: int | None = None) -> str:
        return ""


class AnthropicLLM:
    """Claude via the official SDK."""

    def __init__(self, settings: Settings) -> None:
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - depends on extras
            raise LLMError(
                "anthropic package missing — pip install 'wiki-ingestion[llm]'"
            ) from exc

        kwargs: dict[str, Any] = {}
        if settings.anthropic_api_key:
            kwargs["api_key"] = settings.anthropic_api_key
        # With no api_key the SDK resolves ANTHROPIC_API_KEY / an `ant auth
        # login` profile on its own, so a bare client is the right default.
        self._client = anthropic.Anthropic(**kwargs)
        self.model = settings.llm_model
        self._settings = settings

    def complete(self, prompt: str, system: str | None = None,
                 max_tokens: int | None = None) -> str:
        response = self._client.messages.create(
            model=self.model,
            max_tokens=max_tokens or self._settings.llm_max_tokens,
            system=system or "You are a precise technical editor.",
            thinking={"type": "adaptive"},
            output_config={"effort": self._settings.llm_effort},
            messages=[{"role": "user", "content": prompt}],
        )
        # Check stop_reason before touching content: a refusal returns HTTP 200
        # with an empty (or partial) content array.
        if response.stop_reason == "refusal":
            detail = getattr(response, "stop_details", None)
            raise LLMRefusal(
                f"model declined the request (category={getattr(detail, 'category', None)})"
            )
        return "".join(b.text for b in response.content if b.type == "text").strip()


class OpenAICompatibleLLM:
    """LiteLLM / vLLM / Ollama gateway speaking the OpenAI chat completions API."""

    def __init__(self, settings: Settings) -> None:
        import httpx

        self._client = httpx.Client(
            base_url=settings.llm_base_url.rstrip("/"),
            timeout=httpx.Timeout(300.0, connect=10.0),
            headers=(
                {"Authorization": f"Bearer {settings.llm_api_key}"}
                if settings.llm_api_key
                else {}
            ),
        )
        self.model = settings.llm_model
        self._settings = settings

    def complete(self, prompt: str, system: str | None = None,
                 max_tokens: int | None = None) -> str:
        payload = {
            "model": self.model,
            "max_tokens": max_tokens or self._settings.llm_max_tokens,
            "messages": [
                {"role": "system", "content": system or "You are a precise technical editor."},
                {"role": "user", "content": prompt},
            ],
        }
        resp = self._client.post("/chat/completions", json=payload)
        resp.raise_for_status()
        data = resp.json()
        return (data["choices"][0]["message"]["content"] or "").strip()


def get_llm(settings: Settings | None = None) -> LLMClient:
    settings = settings or get_settings()
    if settings.llm_provider == "anthropic":
        return AnthropicLLM(settings)
    if settings.llm_provider == "openai_compatible":
        return OpenAICompatibleLLM(settings)
    return NullLLM()


# ---------------------------------------------------------------------------
# JSON helpers — models fence their JSON often enough to be worth handling once.
# ---------------------------------------------------------------------------
_FENCE = re.compile(r"^```(?:json|markdown)?\s*|\s*```$", re.MULTILINE)


def strip_fences(text: str) -> str:
    return _FENCE.sub("", text).strip()


def parse_json(text: str) -> Any:
    cleaned = strip_fences(text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Last resort: grab the outermost object/array.
        for opener, closer in (("{", "}"), ("[", "]")):
            start, end = cleaned.find(opener), cleaned.rfind(closer)
            if start != -1 and end > start:
                try:
                    return json.loads(cleaned[start : end + 1])
                except json.JSONDecodeError:
                    continue
        raise
