"""Thin pytest fixtures for Node 12 Adaptive Hierarchical Retrieval Scope Planner tests."""
from __future__ import annotations

import pytest

from pipeline.folder_selection import AuthorizedFolderRegistry, FolderSelectionConfig, FolderSelectionEngine
from pipeline.tests.helpers_nodes import (
    make_ambiguity_result,
    make_sample_corpus_chunks,
    make_understanding,
)

__all__ = ["make_ambiguity_result", "make_sample_corpus_chunks", "make_understanding"]


@pytest.fixture
def sample_registry() -> AuthorizedFolderRegistry:
    return AuthorizedFolderRegistry.from_chunks(make_sample_corpus_chunks(), source_label="test_corpus")


@pytest.fixture
def sample_engine(sample_registry: AuthorizedFolderRegistry) -> FolderSelectionEngine:
    return FolderSelectionEngine(registry=sample_registry, config=FolderSelectionConfig())
