"""Read published course aggregates for explicit, single-code feedback queries."""
import logging
import re

from . import entities, retriever

logger = logging.getLogger(__name__)
_CODE = r"[a-z]{2,4}[ -]?\d{2,4}[a-z]?"
_FEEDBACK = r"(?:student |course )?(?:feedback|reviews?|ratings?)"
_REQUEST = re.compile(
    rf"(?:please )?(?:(?:give|show|tell) me |what (?:are|is) |how are |any )?(?:the )?"
    rf"(?:{_FEEDBACK} (?:(?:on|for|of|about) )?(?:course )?({_CODE})|"
    rf"(?:course )?({_CODE}) {_FEEDBACK})[.?!]*", re.I | re.ASCII
)
_CLARIFY = "Please send the full course code for Campus Pulse feedback."


def _course_code(state):
    text = " ".join(state["query"].split())
    history = state.get("history") or []
    match = _REQUEST.fullmatch(text)
    if match:
        code = match[1] or match[2]
    elif (history and history[-1].get("role") == "assistant"
          and str(history[-1].get("content", "")).startswith(_CLARIFY)
          and re.fullmatch(_CODE, text, re.I | re.ASCII)):
        code = text
    else:
        return None
    return code


def matches(state):
    return _course_code(state) is not None


def lookup(state):
    code = _course_code(state)
    if not code:
        return None
    code = re.sub(r"[ -]", "", code).upper()
    try:
        # Prefix matches are suggestions only, even with a single candidate.
        rows = entities.query(
            """SELECT code,title FROM campus_entities WHERE category='course'
               AND code LIKE %s ORDER BY code LIMIT 6""", (code + "%",))
        if not rows or rows[0]["code"] != code:
            options = "\n".join(f"- {r['code']} — {r['title']}" for r in rows)
            detail = f"\n\nPossible matches for {code}\n{options}" if rows else f" I couldn't find {code} in the review catalogue."
            return {"answer": _CLARIFY + detail, "sources": [], "pulse_cache_skip": True}
        # Return published aggregates directly. The linked document enforces
        # student-only access to anonymous comments when it is opened.
        evidence = retriever.retrieve({"category": "course", "lookup_terms": [code]}, False)
        if not evidence:
            raise ValueError("Missing course evidence")
        summary = evidence["text"].partition("\n")[2].strip()
        if summary == "No matching published student reviews.":
            summary = f"No published student reviews for {code} yet."
        source = {"title": evidence["title"], "path": evidence["path"], "cluster": "Campus Pulse"}
        return {"answer": "Campus Pulse — " + summary, "sources": [source], "pulse_category": "course"}
    except Exception:
        logger.warning("Course feedback lookup failed", exc_info=True)
        return {"answer": "Campus Pulse feedback is temporarily unavailable. Please try again shortly.",
                "sources": [], "pulse_cache_skip": True}
