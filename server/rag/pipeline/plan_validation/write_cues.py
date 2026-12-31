"""Shared independent action cues for plan validation."""
import re

_WRITE_ACTION_RE = re.compile(
    r"\b(?:add|create|schedule|book|delete|remove|cancel|reschedule|update|modify|edit|post|submit|report|confirm|resolve)\b"
    r".{0,40}?\b(?:event|meeting|reminder|class|calendar|schedule|slot|review|record|issue)\b",
    re.IGNORECASE,
)

def requests_write(query: str) -> bool:
    for match in _WRITE_ACTION_RE.finditer(query):
        if not re.search(r"\bhow (?:do|can|should|would) (?:i|we)\s*$", query[:match.start()], re.I):
            return True
    return False
