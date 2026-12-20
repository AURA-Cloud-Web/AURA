"""Thin pytest fixtures for Nodes 7-10 Unified Semantic Query Understanding tests."""
from __future__ import annotations

from typing import Any, Callable

import pytest

from pipeline.inference_router import InferenceRouter
from pipeline.tests.helpers_nodes import (
    FakeRouterHarness,
    build_synthetic_understanding_index,
)
from pipeline.understanding.engine import QueryUnderstandingEngine
from pipeline.understanding.node10_entities.candidate_lookup import AuthorizedEntityIndex
from pipeline.understanding.semantic_analyzer import SemanticAnalyzer
from pipeline.understanding.semantic_schemas import UnderstandingInput
from pipeline.understanding.upstream_adapter import build_understanding_input


@pytest.fixture
def synthetic_index() -> AuthorizedEntityIndex:
    return build_synthetic_understanding_index()


@pytest.fixture
def make_input():
    def _factory(query: str, **kwargs: Any) -> UnderstandingInput:
        return build_understanding_input(query, **kwargs)

    return _factory


@pytest.fixture
def make_engine(synthetic_index: AuthorizedEntityIndex, monkeypatch: pytest.MonkeyPatch):
    def _factory(
        response: dict[str, Any] | str | Callable[..., str] | None = None,
        *,
        exc: BaseException | None = None,
        index: AuthorizedEntityIndex | None = None,
        decomposition_limits: Any = None,
    ) -> tuple[QueryUnderstandingEngine, FakeRouterHarness]:
        harness = FakeRouterHarness(response=response, exc=exc)
        monkeypatch.setattr(InferenceRouter, "call_with_rotation", staticmethod(harness.call_with_rotation))
        monkeypatch.setattr(InferenceRouter, "model_name", staticmethod(lambda: "fake-model"))
        analyzer = SemanticAnalyzer(model="fake-model")
        engine = QueryUnderstandingEngine(
            entity_index=index if index is not None else synthetic_index,
            semantic_analyzer=analyzer,
            decomposition_limits=decomposition_limits,
        )
        return engine, harness

    return _factory
