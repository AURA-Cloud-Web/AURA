"""Opt-in LangSmith tracing with content hidden by default."""
import os
from contextlib import contextmanager
from functools import lru_cache

from pipeline.campus_pulse import enabled as pulse_enabled

from langsmith import Client, tracing_context


def configure_tracing():
    # Set before the first LangChain callback is created, including offline jobs.
    if pulse_enabled() or os.getenv("AURA_TRACE_CONTENT", "false").lower() != "true":
        os.environ["LANGSMITH_HIDE_INPUTS"] = "true"
        os.environ["LANGSMITH_HIDE_OUTPUTS"] = "true"


@lru_cache(maxsize=2)
def _client(content):
    return Client(hide_inputs=not content, hide_outputs=not content)


@contextmanager
def trace_request():
    configure_tracing()
    enabled = os.getenv("LANGSMITH_TRACING", "false").lower() == "true"
    content = not pulse_enabled() and os.getenv("AURA_TRACE_CONTENT", "false").lower() == "true"
    with tracing_context(enabled=enabled, client=_client(content) if enabled else None,
                         project_name=os.getenv("LANGSMITH_PROJECT", "aura")):
        yield
