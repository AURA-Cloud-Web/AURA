"""Node 8: Resolve-then-render contextual reference resolution and standalone rewriting."""

from .frame_renderer import StandaloneRewriter
from .resolver import resolve_references

__all__ = ["StandaloneRewriter", "resolve_references"]
