"""LLM provider abstraction with a deterministic, key-free default.

Providers
---------
``heuristic``        no network, no key. ``structured`` returns the deterministic
                     values the caller computed (``context["heuristic_hint"]``)
                     validated against the schema, and ``classify_intent`` uses
                     keyword scoring. Provider/model/token/cost are still
                     recorded so observability is identical across providers.
``openai``           Chat Completions with ``response_format=json_object``.
``anthropic``        Messages API, JSON-only system prompt.
``openai_compatible``any OpenAI-shaped endpoint (``llm_base_url``), e.g. vLLM.

Every result carries provider, model, token estimate and cost estimate. Cost is
0.0 for the heuristic provider. A structured call always returns a dict that
validated against the caller's pydantic schema; failures raise ``LLMError`` and
callers fall back explicitly.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Type

import httpx
from pydantic import BaseModel, ValidationError

from app.ai._state import INTENTS
from app.core.config import settings

log = logging.getLogger("agroconnect.ai.llm")

# Documented price estimates in USD per 1M tokens (used only for cost reporting).
PRICING_PER_MILLION: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
}


class LLMError(RuntimeError):
    """Raised when a provider cannot return a schema-valid object."""


@dataclass
class LLMResult:
    data: dict[str, Any]
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int
    raw: dict[str, Any] | None = None
    fallback_reason: str | None = None

    @property
    def meta(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
            "fallback_reason": self.fallback_reason,
        }


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 characters per token), stated as an estimate."""
    if not text:
        return 0
    return max(1, len(text) // 4)


def estimate_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    pricing = PRICING_PER_MILLION.get(model)
    if not pricing:
        return 0.0
    return round((tokens_in / 1_000_000) * pricing[0] + (tokens_out / 1_000_000) * pricing[1], 8)


def _json_prompt(prompt: str, schema: Type[BaseModel], context: dict[str, Any]) -> str:
    return (
        f"{prompt}\n\n"
        "Respond with a single JSON object only, no prose, matching this JSON schema:\n"
        f"{json.dumps(schema.model_json_schema(), default=str)}\n\n"
        f"Context:\n{json.dumps(context, default=str, ensure_ascii=False)}"
    )


# --------------------------------------------------------------------------- #
# heuristic provider
# --------------------------------------------------------------------------- #
KEYWORD_WEIGHTS: dict[str, tuple[str, ...]] = {
    "price_inquiry": ("price", "market price", "how much", "going rate", "cost per", "rate for"),
    "new_listing": ("i have", "i harvested", "harvest", "selling", "for sale", "crates of",
                    "bags of", "ready for pickup", "list my"),
    "match_request": ("find buyer", "find a buyer", "looking for", "i need", "need supply",
                      "looking to buy", "match me", "who wants", "supply me"),
    "quality_check": ("quality", "grade", "damaged", "damage", "inspect", "photo", "looks ripe"),
    "food_loss": ("spoil", "spoilage", "waste", "perish", "urgent sale", "rescue", "going bad"),
    "negotiation": ("offer", "negotiate", "counter", "fair price", "quote", "bargain"),
    "risk_review": ("fraud", "suspicious", "duplicate", "fake", "risk", "scam", "unpaid"),
}


class HeuristicProvider:
    name = "heuristic"

    def __init__(self, model: str = "deterministic-rules-v1") -> None:
        self.model = model

    # -- structured ------------------------------------------------------- #
    def structured(self, prompt: str, schema: Type[BaseModel], context: dict[str, Any] | None = None) -> LLMResult:
        context = context or {}
        started = time.perf_counter()
        hint = context.get("heuristic_hint")
        candidate: dict[str, Any] = dict(hint) if isinstance(hint, dict) else {}
        # Fill required fields that the caller could not determine with safe,
        # explicitly-typed defaults so the schema stays valid.
        for name, field_info in schema.model_fields.items():  # type: ignore[attr-defined]
            if name in candidate:
                continue
            if getattr(field_info, "is_required", lambda: False)():
                candidate[name] = self._default_for(field_info.annotation)
        try:
            validated = schema(**candidate).model_dump(mode="json")
        except ValidationError as exc:  # pragma: no cover - callers pass valid hints
            raise LLMError(f"heuristic structured output failed validation: {exc}") from exc
        elapsed = int((time.perf_counter() - started) * 1000)
        text = f"{prompt}{context}"
        return LLMResult(
            data=validated,
            provider=self.name,
            model=self.model,
            tokens_in=estimate_tokens(text),
            tokens_out=estimate_tokens(json.dumps(validated, default=str)),
            cost_usd=0.0,
            latency_ms=elapsed,
            fallback_reason="deterministic provider: values come from caller-computed rules",
        )

    @staticmethod
    def _default_for(annotation: Any) -> Any:
        name = getattr(annotation, "__name__", str(annotation))
        if name in {"str"}:
            return ""
        if name in {"int"}:
            return 0
        if name in {"float"}:
            return 0.0
        if name in {"bool"}:
            return False
        if name in {"list", "List"} or "list" in str(annotation):
            return []
        if "dict" in str(annotation):
            return {}
        return None

    # -- intent ----------------------------------------------------------- #
    def classify_intent(self, text: str, context: dict[str, Any] | None = None) -> LLMResult:
        started = time.perf_counter()
        lowered = (text or "").lower()
        scores: dict[str, int] = {}
        matched: dict[str, list[str]] = {}
        for intent, phrases in KEYWORD_WEIGHTS.items():
            hits = [phrase for phrase in phrases if phrase in lowered]
            if hits:
                scores[intent] = len(hits)
                matched[intent] = hits
        if scores:
            intent = max(scores, key=lambda key: (scores[key], -INTENTS.index(key)))
            total = sum(scores.values())
            confidence = round(min(0.9, 0.45 + 0.15 * scores[intent]) * (scores[intent] / total + 0.5), 3)
        else:
            intent = "general"
            confidence = 0.25
            matched = {}
        data = {
            "intent": intent,
            "confidence": round(min(confidence, 0.95), 3),
            "reason": (
                f"keyword matches: {matched}" if matched
                else "no keyword matched; defaulting to general"
            ),
        }
        return LLMResult(
            data=data,
            provider=self.name,
            model=self.model,
            tokens_in=estimate_tokens(text),
            tokens_out=estimate_tokens(json.dumps(data)),
            cost_usd=0.0,
            latency_ms=int((time.perf_counter() - started) * 1000),
            fallback_reason="deterministic keyword classifier",
        )


# --------------------------------------------------------------------------- #
# HTTP providers
# --------------------------------------------------------------------------- #
def _extract_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise LLMError(f"provider returned non-JSON content: {text[:200]}")


class _HTTPProvider:
    name = "http"
    default_base_url = ""

    def __init__(self, *, api_key: str, model: str, base_url: str | None = None,
                 timeout: float | None = None, temperature: float | None = None,
                 max_tokens: int | None = None) -> None:
        if not api_key:
            raise LLMError("an API key is required for this provider")
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or self.default_base_url).rstrip("/")
        self.timeout = timeout or settings.llm_timeout_seconds
        self.temperature = settings.llm_temperature if temperature is None else temperature
        self.max_tokens = max_tokens or settings.llm_max_tokens

    # each provider implements the raw call
    def _complete(self, prompt: str, schema: Type[BaseModel], context: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        raise NotImplementedError

    def structured(self, prompt: str, schema: Type[BaseModel], context: dict[str, Any] | None = None) -> LLMResult:
        context = context or {}
        started = time.perf_counter()
        text, raw = self._complete(prompt, schema, context)
        try:
            candidate = _extract_json(text)
        except Exception as exc:
            raise LLMError(f"{self.name} structured call failed: {exc}") from exc
        try:
            data = schema(**candidate).model_dump(mode="json")
        except ValidationError as exc:
            raise LLMError(f"{self.name} returned schema-invalid JSON: {exc}") from exc
        prompt_text = _json_prompt(prompt, schema, context)
        tokens_in = estimate_tokens(prompt_text)
        tokens_out = estimate_tokens(text)
        return LLMResult(
            data=data,
            provider=self.name,
            model=self.model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=estimate_cost(self.model, tokens_in, tokens_out),
            latency_ms=int((time.perf_counter() - started) * 1000),
            raw=raw,
        )

    def classify_intent(self, text: str, context: dict[str, Any] | None = None) -> LLMResult:
        from pydantic import Field

        class IntentClassification(BaseModel):
            intent: str = Field(description=f"one of {', '.join(INTENTS)}")
            confidence: float = Field(ge=0, le=1)
            reason: str = ""

        try:
            result = self.structured(
                "Classify the farmer/buyer message into one AGROCONNECT intent.",
                IntentClassification,
                {"message": text, "context": context or {}},
            )
        except LLMError as exc:
            fallback = HeuristicProvider().classify_intent(text, context)
            fallback.fallback_reason = f"{self.name} failed ({exc}); keyword fallback used"
            return fallback
        if result.data["intent"] not in INTENTS:
            result.data["intent"] = "general"
        return result


class OpenAIProvider(_HTTPProvider):
    name = "openai"
    default_base_url = "https://api.openai.com/v1"

    def _complete(self, prompt: str, schema: Type[BaseModel], context: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        user_content: Any = _json_prompt(prompt, schema, context)
        image_url = context.get("image_url")
        if image_url:
            user_content = [
                {"type": "text", "text": user_content},
                {"type": "image_url", "image_url": {"url": image_url}},
            ]
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "You are a careful agricultural market analyst. Return JSON only."},
                {"role": "user", "content": user_content},
            ],
        }
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=self.timeout,
        )
        response.raise_for_status()
        body = response.json()
        text = body["choices"][0]["message"]["content"]
        return text, body


class OpenAICompatibleProvider(OpenAIProvider):
    name = "openai_compatible"
    default_base_url = "http://localhost:8000/v1"


class AnthropicProvider(_HTTPProvider):
    name = "anthropic"
    default_base_url = "https://api.anthropic.com/v1"

    def _complete(self, prompt: str, schema: Type[BaseModel], context: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "system": "You are a careful agricultural market analyst. Return a single JSON object only.",
            "messages": [{"role": "user", "content": _json_prompt(prompt, schema, context)}],
        }
        response = httpx.post(
            f"{self.base_url}/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=self.timeout,
        )
        response.raise_for_status()
        body = response.json()
        blocks = body.get("content") or []
        text = "".join(block.get("text", "") for block in blocks if isinstance(block, dict))
        return text, body


def get_llm() -> Any:
    """Return the configured provider (heuristic when no key is present)."""
    provider = settings.llm_provider
    if provider == "heuristic" or not settings.llm_api_key:
        return HeuristicProvider()
    if provider == "openai":
        return OpenAIProvider(api_key=settings.llm_api_key, model=settings.llm_model)
    if provider == "anthropic":
        return AnthropicProvider(api_key=settings.llm_api_key, model=settings.llm_model)
    if provider == "openai_compatible":
        return OpenAICompatibleProvider(
            api_key=settings.llm_api_key, model=settings.llm_model, base_url=settings.llm_base_url
        )
    return HeuristicProvider()


@lru_cache(maxsize=1)
def provider_status() -> dict[str, Any]:
    """Provider mode report used by ``GET /ai/health``."""
    provider = settings.llm_provider
    live = provider != "heuristic" and bool(settings.llm_api_key)
    return {
        "provider": provider if live else "heuristic",
        "configured_provider": provider,
        "model": settings.llm_model if live else "deterministic-rules-v1",
        "mode": "live" if live else "deterministic_fallback",
        "api_key_configured": bool(settings.llm_api_key),
        "vision_provider": settings.vision_provider,
        "vision_mode": "live" if settings.vision_provider != "heuristic" and settings.llm_api_key
        else "deterministic_fallback",
        "pricing_table_usd_per_million": {k: list(v) for k, v in PRICING_PER_MILLION.items()},
        "note": "Cost values are token-based estimates, not billing records.",
    }


def classify_intent(message: str, context: dict[str, Any] | None = None) -> LLMResult:
    return get_llm().classify_intent(message, context)


__all__ = [
    "LLMError",
    "LLMResult",
    "HeuristicProvider",
    "OpenAIProvider",
    "AnthropicProvider",
    "OpenAICompatibleProvider",
    "get_llm",
    "classify_intent",
    "estimate_tokens",
    "estimate_cost",
    "provider_status",
    "PRICING_PER_MILLION",
]
