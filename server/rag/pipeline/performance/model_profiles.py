"""Deployment-owned capability and price profiles for the existing router."""
from __future__ import annotations

import hashlib
import math
import os
import re
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .contracts import DataClass, InferenceTask, TaskType, TokenUsage

_GUJARATI = re.compile(r"[\u0a80-\u0aff]")
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")


class Pricing(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    version: str = Field(min_length=1)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    input_per_million: float = Field(ge=0)
    output_per_million: float = Field(ge=0)
    cached_input_per_million: float | None = Field(default=None, ge=0)

    def cost(self, usage: TokenUsage, *, estimate=False) -> float | None:
        if usage.input_tokens is None or usage.output_tokens is None:
            return None
        cached = usage.cached_input_tokens
        if cached is None and self.cached_input_per_million is not None and not estimate:
            return None
        cached = min(usage.input_tokens, cached or 0)
        if cached and self.cached_input_per_million is None:
            return None
        return (
            (usage.input_tokens - cached) * self.input_per_million
            + cached * (self.cached_input_per_million or 0)
            + usage.output_tokens * self.output_per_million
        ) / 1_000_000

    def upper_cost(self, input_tokens: int, output_tokens: int) -> float:
        """Price an attempt without assuming any provider cache hits."""
        input_rate = max(self.input_per_million, self.cached_input_per_million or 0)
        return (input_tokens * input_rate + output_tokens * self.output_per_million) / 1_000_000


class ModelProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    provider: str
    model: str
    revision: str = Field(min_length=1)
    enabled: bool = True
    context_window: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)
    tasks: frozenset[TaskType]
    data_classes: frozenset[DataClass]
    key_sources: frozenset[str]
    evaluated_languages: frozenset[str]
    evaluated_complexity: int = Field(ge=0, le=5)
    supports_structured: bool = False
    supports_streaming: bool = False
    supports_stream_usage: bool = False
    supports_tools: bool = False
    evaluated_p95_ms: float | None = Field(default=None, gt=0)
    pricing: Pricing | None = None

    def accepts_task(self, task: InferenceTask, source: str) -> bool:
        return (
            self.enabled and task.kind in self.tasks
            and task.data_class in self.data_classes and source in self.key_sources
            and task.complexity <= self.evaluated_complexity
            and (not task.language or task.language in self.evaluated_languages)
        )

    def accepts_wire(self, params, input_tokens, output_tokens, seconds) -> bool:
        languages = set()
        for message in params.get("messages") or ():
            if isinstance(message, dict):
                content = str(message.get("content") or "")
                if _GUJARATI.search(content):
                    languages.add("gu")
                if _DEVANAGARI.search(content):
                    languages.add("hi")
        return (
            languages.issubset(self.evaluated_languages)
            and output_tokens <= self.max_output_tokens
            and input_tokens + output_tokens + 64 <= self.context_window
            and (self.supports_structured or not params.get("response_format"))
            and (self.supports_streaming or not params.get("stream"))
            and (self.supports_tools or not (params.get("tools") or params.get("functions")))
            and (seconds is None or self.evaluated_p95_ms is None
                 or self.evaluated_p95_ms < seconds * 1000)
        )

    def rank(self):
        return self.evaluated_p95_ms if self.evaluated_p95_ms is not None else math.inf


class ModelRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = Field(min_length=1)
    models: tuple[ModelProfile, ...]

    def profile(self, provider, model):
        return next((entry for entry in self.models if (entry.provider, entry.model) == (provider, model)), None)


@lru_cache(maxsize=4)
def _load(raw):
    registry = ModelRegistry.model_validate_json(raw)
    keys = {(entry.provider, entry.model) for entry in registry.models}
    if len(keys) != len(registry.models):
        raise ValueError("Duplicate model profiles")
    return registry


def configured_registry():
    raw = os.getenv("AURA_MODEL_PROFILES")
    if not raw:
        return None
    try:
        return _load(raw)
    except (ValidationError, ValueError):
        from pipeline.exceptions import RAGPipelineError
        raise RAGPipelineError("The configured model capability registry is invalid.") from None


def effective_registry() -> ModelRegistry:
    """Return configured_registry() when AURA_MODEL_PROFILES is set, otherwise
    synthesize a validated ModelRegistry reflecting actual configured env models
    without inventing credentials or unsupported capabilities."""
    explicit = configured_registry()
    if explicit is not None:
        return explicit

    groq_model = (os.getenv("GROQ_MODEL") or "").strip() or "openai/gpt-oss-120b"
    groq_util = (os.getenv("GROQ_UTILITY_MODEL") or "").strip() or "openai/gpt-oss-20b"
    gemini_model = (os.getenv("GEMINI_MODEL") or "").strip() or "gemini-3.6-flash"
    gemini_util = (os.getenv("GEMINI_UTILITY_MODEL") or "").strip() or "gemini-3.5-flash-lite"

    all_tasks = frozenset({
        TaskType.UTILITY, TaskType.GENERATION, TaskType.SAFETY,
        TaskType.UNDERSTANDING, TaskType.PLANNING, TaskType.VALIDATION,
        TaskType.CORRECTION, TaskType.RECOVERY,
    })
    util_tasks = frozenset({
        TaskType.UTILITY, TaskType.SAFETY, TaskType.UNDERSTANDING,
        TaskType.PLANNING, TaskType.VALIDATION, TaskType.CORRECTION,
    })
    both_classes = frozenset({DataClass.PUBLIC, DataClass.RESTRICTED})
    both_sources = frozenset({"platform", "user"})
    langs = frozenset({"en", "hi", "gu"})

    specs: list[ModelProfile] = [
        ModelProfile(
            provider="groq",
            model=groq_model,
            revision="env-default-v1",
            context_window=131072,
            max_output_tokens=16384,
            tasks=all_tasks,
            data_classes=both_classes,
            key_sources=both_sources,
            evaluated_languages=langs,
            evaluated_complexity=5,
            supports_structured=True,
            supports_streaming=True,
            supports_stream_usage=True,
            supports_tools=True,
        ),
    ]
    if groq_util != groq_model:
        specs.append(
            ModelProfile(
                provider="groq",
                model=groq_util,
                revision="env-default-v1",
                context_window=131072,
                max_output_tokens=8192,
                tasks=util_tasks,
                data_classes=both_classes,
                key_sources=both_sources,
                evaluated_languages=langs,
                evaluated_complexity=3,
                supports_structured=True,
                supports_streaming=True,
                supports_stream_usage=True,
                supports_tools=True,
            )
        )
    specs.append(
        ModelProfile(
            provider="gemini",
            model=gemini_model,
            revision="env-default-v1",
            context_window=1048576,
            max_output_tokens=65536,
            tasks=all_tasks,
            data_classes=both_classes,
            key_sources=both_sources,
            evaluated_languages=langs,
            evaluated_complexity=5,
            supports_structured=True,
            supports_streaming=True,
            supports_stream_usage=True,
            supports_tools=True,
        )
    )
    if gemini_util != gemini_model:
        specs.append(
            ModelProfile(
                provider="gemini",
                model=gemini_util,
                revision="env-default-v1",
                context_window=1048576,
                max_output_tokens=32768,
                tasks=util_tasks,
                data_classes=both_classes,
                key_sources=both_sources,
                evaluated_languages=langs,
                evaluated_complexity=3,
                supports_structured=True,
                supports_streaming=True,
                supports_stream_usage=True,
                supports_tools=True,
            )
        )
    return ModelRegistry(version=f"env-synthesized-{routing_revision()}", models=tuple(specs))


def routing_revision():
    """Fingerprint model compatibility without serializing credentials."""
    import json

    values = {
        name: os.getenv(name, "")
        for name in ("GROQ_MODEL", "GEMINI_MODEL", "GROQ_UTILITY_MODEL", "GEMINI_UTILITY_MODEL",
                     "LLM_PROVIDER_ORDER", "AURA_MODEL_PROFILES")
    }
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:12]
