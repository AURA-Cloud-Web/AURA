"""Match a question that names a degree programme to that programme's own pages.

Programme pages read alike, and many use only a short name: the Mathematics and
Computing page mostly says "MnC". A reranker then scores another programme's
curriculum above the right one. The ``program_name`` field is too coarse to
help (most B.Tech. pages carry only "B.Tech."), but page titles name one
programme reliably.
"""
import os
import re
from dataclasses import fields

_BT = r"\bb\.?\s?tech\b\.?"
_MT = r"\bm\.?\s?tech\b\.?"
_MSC = r"\bm\.?\s?sc\b\.?"
_MDES = r"\bm\.?\s?des\b\.?"
_BSMS = r"\bbs\s?[-–—+]?\s?ms\b"
# What may stand between a degree and its subject: "B.Tech. (Honours) in ICT".
_JOIN = r"[\s(\-–—]*(?:hono?u?rs\)?\s*)?(?:(?:degree|program(?:me)?)\s+)?(?:in\s+)?\(?"
_AND = r"\s*(?:and|&)\s*"

# (programme, names, the name its pages use). Narrower names come first, because
# a matched name is not read again: "ICT-CS" must not also count as "ICT".
_PROGRAMMES = tuple((key, re.compile(pattern, re.IGNORECASE), page_name) for key, pattern, page_name in (
    ("btech-ict-cs", (rf"(?:{_BT}{_JOIN})?\bict[\s\-–]*cs\b"
                     rf"|(?:{_BT}{_JOIN})?\bict\)?\s+with\s+(?:a\s+)?minor\s+in\s+computational\s+science\b"
                     r"|\bminor\s+in\s+computational\s+science\b"), "minor in Computational Science"),
    ("btech-ict-ras", (rf"(?:{_BT}{_JOIN})?\bict\)?\s+with\s+(?:a\s+)?minor\s+in\s+(?:robotics\b(?:{_AND}autonomous\s+systems\b)?|ras\b)"
                      rf"|\brobotics{_AND}autonomous\s+systems\b|\bras\s+minor\b|\bminor\s+in\s+(?:ras|robotics)\b"),
     "Robotics and Autonomous Systems"),
    ("bsms-ds", rf"{_BSMS}{_JOIN}(?:ds\b|data\s+science\b)(?:\s*(?:and|&|-)?\s*(?:ai\b|artificial\s+intelligence\b))?",
     "Data Science & Artificial Intelligence"),
    ("bsms-it", rf"{_BSMS}{_JOIN}(?:it\b|information\s+technology\b)", "Information Technology"),
    ("mtech-csml", rf"{_MT}{_JOIN}(?:cs\s*(?:and|&|-)?\s*ml\b|computer\s+science{_AND}machine\s+learning\b)", "CS&ML"),
    ("mtech-ec", rf"{_MT}{_JOIN}ece?\b", "EC"),
    ("mtech-ict", rf"{_MT}{_JOIN}ict\b", "ICT"),
    ("msc-it", rf"{_MSC}{_JOIN}(?:it\b|information\s+technology\b)", "IT"),
    ("msc-ds", rf"{_MSC}{_JOIN}(?:ds\b|data\s+science\b)", "Data Science"),
    ("msc-aa", rf"{_MSC}{_JOIN}(?:aa\b|agri\w*\s+analytics\b)", "Agriculture Analytics"),
    ("mdes-iuxd", rf"(?:{_MDES}{_JOIN})?(?:\biuxd\b|\bintelligent\s+user\s+experience\s+design\b)",
     "Intelligent User Experience Design"),
    ("mdes-cd", rf"{_MDES}{_JOIN}(?:cd\b|communication\s+design\b)", "Communication Design"),
    # "MNC" on its own is usually a multinational company.
    ("btech-mnc", (rf"(?:{_BT}{_JOIN})?\bmath(?:ematic)?s{_AND}computing\b|{_BT}{_JOIN}mnc\b|(?-i:\bMnC\b)"
                  r"|\bmnc\b(?=\s+(?:branch|program|student|curriculum|course|syllabus))"), "MnC"),
    ("btech-evd", rf"(?:{_BT}{_JOIN})?(?:\bevd\b|\belectronics{_AND}vlsi(?:\s+design)?\b)", "EVD"),
    ("btech-csai", rf"(?:{_BT}{_JOIN})?(?:\bcs\s*(?:and|&|-)?\s*ai\b|\bcomputer\s+science{_AND}artificial\s+intelligence\b)",
     "CS and AI"),
    ("btech-ece-ai", (rf"(?:{_BT}{_JOIN})?(?:\bece\b(?:[\s-]*(?:and|with|&)?\s*ai\b)?"
                     rf"|\belectronics{_AND}communication\s+engineering\b)"), "ECE-AI"),
    ("btech-ict", rf"{_BT}{_JOIN}(?:ict\b|information{_AND}communication\s+technology\b)", "ICT"),
))

# A subject named without its degree ("MSc IT or DS", "MnC vs ICT") may mean any
# programme in that subject, so none of them counts as a different programme.
_SUBJECTS = tuple((re.compile(pattern), keys) for pattern, keys in (
    (r"(?i:\bict\b)", {"btech-ict", "btech-ict-cs", "btech-ict-ras", "mtech-ict"}),
    (r"\bIT\b|(?i:\binformation\s+technology\b)", {"msc-it", "bsms-it"}),
    (r"\bDS\b|(?i:\bdata\s+science\b)", {"msc-ds", "bsms-ds"}),
    (r"\bAA\b|(?i:\bagri\w*\s+analytics\b)", {"msc-aa"}),
    (r"\bCD\b|(?i:\bcommunication\s+design\b)", {"mdes-cd"}),
    (r"(?i:\bhono?u?rs\b|\bminors?\b|\brobotics\b)", {"btech-ict-cs", "btech-ict-ras"}),
))
_OPEN = re.compile(
    r"\b(?:other|another|different|all|any|every|each)\s+(?:[\w.]+\s+)?(?:program(?:me)?|branch|degree|stream|course|b\.?tech|m\.?tech)",
    re.IGNORECASE)


def enabled():
    return os.getenv("AURA_RAG_PROGRAMME_NAMES", "false").strip().lower() == "true"


def _named(text):
    """Programmes named in full, where each was named, and the unread remainder."""
    text = text or ""
    found = []
    for key, pattern, page_name in _PROGRAMMES:
        for match in pattern.finditer(text):
            found.append((key, match.span(), page_name))
        text = pattern.sub(lambda m: " " * len(m[0]), text)
    return found, text


def programmes_in(text):
    return {key for key, _, _ in _named(text)[0]}


def programme_spans(text):
    """Return source offsets for explicit programme mentions."""
    return tuple(sorted(span for _, span, _ in _named(text)[0]))


def single_programme_mention(text):
    """Return the explicit spelling of one recognized programme, if unambiguous."""
    matches = _named(text)[0]
    if len(matches) != 1:
        return None
    _, (start, end), _ = matches[0]
    return text[start:end]


def with_page_names(query):
    """Add the name a programme's pages use when the question uses another one.

    "the Mathematics and Computing programme" becomes
    "the Mathematics and Computing (MnC) programme".
    """
    query = query or ""
    lowered = query.lower()
    additions = {}
    for _, (_, end), page_name in _named(query)[0]:
        if not re.search(rf"\b{re.escape(page_name.lower())}\b", lowered):
            additions.setdefault(page_name, end)
    for page_name, end in sorted(additions.items(), key=lambda item: item[1], reverse=True):
        # Stay outside a closing bracket: "B.Tech (Maths and Computing)".
        if query[end:end + 1] == ")":
            end += 1
        query = f"{query[:end]} ({page_name}){query[end:]}"
    return query


def without_other_programmes(query, candidates):
    """Drop pages about another programme when the question names its own.

    Pages whose title names no programme always stay. Nothing is dropped unless
    the search also found a page about a programme the question names. A question
    that asks about other programmes too keeps everything.
    """
    found, rest = _named(query)
    if not found or _OPEN.search(query):
        return candidates
    named = {key for key, _, _ in found}
    allowed = named.union(*(keys for pattern, keys in _SUBJECTS if pattern.search(rest)))
    if re.search(r"\b(?:hono?u?rs|minors?)\b", query, re.IGNORECASE):
        allowed |= {"btech-ict", "btech-ict-cs", "btech-ict-ras"}
    about = [programmes_in(str((c.get("metadata") or {}).get("title") or "")) for c in candidates]
    if not any(page & named for page in about):
        return candidates
    return [c for c, page in zip(candidates, about) if not page or page & allowed]


# Names above that the index keeps under another id, or as a branch of a programme.
_INDEXED_AS = {
    "btech-ict-cs": ("btech-ict", "ict-cs"), "btech-ict-ras": ("btech-ict", "ict-ras"),
    "bsms-ds": ("bs-ms-dsai", None), "bsms-it": ("bs-ms-it", None),
    "mtech-csml": ("mtech-cs-ml", None), "msc-aa": ("msc-agri-analytics", None),
}


def with_named_programmes(scope, text):
    """The student's scope, opened for the public pages of the other programmes in the question."""
    if scope is None:
        return None
    own = (scope.programme_id, getattr(scope, "branch_id", None))
    named = tuple(sorted(
        {_INDEXED_AS.get(key, (key, None)) for key in programmes_in(text)} - {own, (scope.programme_id, None)},
        key=str))
    if not named:
        return scope
    from api.request_context import WiderScope
    return WiderScope(**{field.name: getattr(scope, field.name) for field in fields(scope)
                         if field.name != "named_programmes"}, named_programmes=named)
