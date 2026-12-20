"""Thin pytest fixtures for Node 11 (REARE) tests."""
from __future__ import annotations

import pytest

from pipeline.ambiguity import AmbiguityResolutionEngine, PendingClarificationStore
from pipeline.tests.helpers_nodes import (
    build_node11_entity_index,
    make_ambiguity_input as make_input,
    make_understanding,
)
from pipeline.understanding.node10_entities.candidate_lookup import AuthorizedEntityIndex

__all__ = ["make_input", "make_understanding"]


@pytest.fixture
def sample_entity_index() -> AuthorizedEntityIndex:
    return build_node11_entity_index()


@pytest.fixture
def initials_choices() -> dict[str, tuple[str, ...]]:
    return {
        "AM": ("Amit Mankodi", "Arpit Mehta"),
        "PM": ("Prasenjit Majumder",),
        "SB": ("Shruti Bhilare",),
    }


@pytest.fixture
def engine(sample_entity_index: AuthorizedEntityIndex) -> AmbiguityResolutionEngine:
    return AmbiguityResolutionEngine(
        entity_index=sample_entity_index,
        clarification_store=PendingClarificationStore(),
    )
