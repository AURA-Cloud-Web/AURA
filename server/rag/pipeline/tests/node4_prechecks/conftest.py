"""Thin pytest fixtures for Node 4 pre-check tests."""
from __future__ import annotations

import pytest

from pipeline.input_processing import InputProcessor
from pipeline.tests.helpers_nodes import (
    NODE4_AUTH as AUTH,
    NODE4_FIXED_NOW as FIXED_NOW,
    NODE4_THREAD as THREAD,
    assess_node4 as assess,
    make_node4_task as make_task,
)

__all__ = ["AUTH", "FIXED_NOW", "THREAD", "assess", "make_task"]


@pytest.fixture
def fixed_now():
    return FIXED_NOW


@pytest.fixture
def authenticated_user():
    return AUTH


@pytest.fixture
def pending_task():
    return make_task()


@pytest.fixture
def process_query():
    return lambda query: InputProcessor().process({"query": query})


@pytest.fixture
def evaluate():
    return assess
