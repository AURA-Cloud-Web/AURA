"""Read teaching feedback separately from the instructor's course reviews."""
import logging
import re

from . import entities, retriever

logger = logging.getLogger(__name__)
_REQUEST = re.compile(
    r"(?:(?:give|show|tell) me |what (?:are|is) |any )?(?:the )?(?:student |teaching )?"
    r"(?:feedback|reviews?|ratings?) (?:for|on|of|about) (?:(prof(?:essor)?|dr)\.? )?"
    r"([^\W\d_][^\d?!,:;]{0,79}?)[.?!]*", re.I
)


def matches(state):
    found = _REQUEST.fullmatch(" ".join(state["query"].split()))
    if not found or found[1] or " " not in found[2]:
        return bool(found and found[1])
    try:
        # "Feedback on Arpit Rana": only when that is a teacher, since it could also be a course.
        return len(entities.matches("professor", [found[2]])) == 1
    except Exception:
        return False


def lookup(state):
    match = _REQUEST.fullmatch(" ".join(state["query"].split()))
    if not match or (not match[1] and " " not in match[2]):
        return None
    try:
        evidence = retriever.retrieve({"category": "professor", "lookup_terms": [match[2]]}, False)
    except Exception:
        logger.warning("Teaching feedback lookup unavailable", exc_info=True)
        return {"answer": "Campus Pulse feedback is temporarily unavailable.", "sources": [], "pulse_cache_skip": True}
    if not evidence and not match[1]:
        return None  # A title without a faculty match may refer to a course.
    if not evidence:
        return {"answer": "I couldn't match a single professor. Please use the full faculty name.",
                "sources": [], "pulse_cache_skip": True}
    summary = evidence["text"].partition("\n")[2].strip()
    if summary == "No matching published student reviews.":
        summary = "No published teaching reviews yet."
    source = {"title": evidence["title"], "path": evidence["path"], "cluster": "Campus Pulse"}
    return {"answer": "Campus Pulse teaching feedback — " + summary,
            "sources": [source], "pulse_category": "professor"}
