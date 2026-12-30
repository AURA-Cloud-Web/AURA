"""Rank operating-hour evidence by subject and clock ranges, independent of folder."""
import re

from .word_forms import word_root

_ASK = re.compile(r"\b(?:timings?|hours?|what time|opening|closing|opens?|closes?|closed|when can i visit)\b", re.I)
_FRAME = set(("what when which time times timing timings opening closing opens closes open close closed working "
              "operating operational visiting visit hours hour are is does do did can will i we the a an for at "
              "of to on in during from until till how late early please tell me show give campus dau "
              "regular normal today tomorrow weekends weekend weekdays weekday").split())
_PERIOD = re.compile(r"\b(?:exams?|examinations?|semester|vacations?|holidays?|weekends?|weekdays?|"
                     r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?)\b", re.I)
_CLOCK = r"(?:[01]?\d|2[0-3])(?:[:.][0-5]\d)?\s*(?:[ap]\.?m\.?|midnight|noon|hrs?)?"
_RANGE = re.compile(rf"\b{_CLOCK}\s*(?:to|[-–—])\s*{_CLOCK}(?!\w)", re.I)
_MARK = re.compile(r"[:.]\d{2}|[ap]\.?m|midnight|noon|hrs?", re.I)
_HOURS = re.compile(r"\b(?:timings?|hours?|opens?|closes?|time|available|mon(?:day)?|daily)\b", re.I)
_HEADERS = re.compile(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", re.M)


def _words(text):
    words = re.findall(r"[a-z0-9]+", text.lower().replace("center", "centre"))
    return {word_root("exam" if w.startswith("examination") else w) for w in words}


def hours_request(query):
    if not query or not _ASK.search(query):
        return None
    query = re.sub(r"\b(open(?:ing)?) and clos(?:e|ing)\b", r"\1", query, flags=re.I)
    if re.search(r"\d|\b(?:or|and|before|after|not|my|compare)\b", query, re.I):
        return None
    query = re.sub(r"[’']s\b", "", query)
    words = re.findall(r"[a-z]+", _PERIOD.sub(" ", query.lower()))
    subject = _words(" ".join(w for w in words if w not in _FRAME))
    if not subject or subject <= _words("centre campus service office facility"):
        return None
    return subject, _words(" ".join(_PERIOD.findall(query)))


_POSSIBLE = re.compile(r"\d[:.]\d\d|\d\s*[ap]\.?m\b|midnight|noon", re.I)


def schedule_fields(meta):
    """Index clock-bearing passages once, without retaining full bodies."""
    # Keep class schedules and course hours in the academic retrieval lane.
    if (meta.get("applicability_scope") not in (None, "global")
            or "/academics/timetable/" in (meta.get("relative_path") or "")):
        return None
    if not _POSSIBLE.search(meta.get("text") or ""):
        return None
    heading = " ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3"))
    body = _HEADERS.sub("", meta.get("text") or "").replace("*", "")
    if not _HOURS.search(heading + " " + body) and not _PERIOD.search(body):
        return None
    ranges = [m for m in _RANGE.finditer(body) if _MARK.search(m[0])]
    if not ranges and not re.search(r"\b(?:opens?|closes?)\s+(?:at\s+)?\d{1,2}(?:[:.]\d\d|\s*[ap]\.?m)", body, re.I):
        return None
    # The page may introduce its everyday name only in the description
    # ("X is the Y of ..."). Do not promote incidental mentions elsewhere.
    aliases = re.findall(r"\b(?:is|known as|also called) (?:the )?([\w -]{2,60}?)(?= of | at |[.,;])", body, re.I)
    aliases.extend(re.findall(r"\(([A-Z]{2,6})\)", body))
    # Service names can also be inline labels immediately before a range.
    for match in ranges:
        prefix = body[max(0, match.start() - 90):match.start()].split("\n")[-1]
        if _HOURS.search(prefix):
            aliases.append(prefix)
    periods = _words(" ".join(_PERIOD.findall(body + " " + heading)))
    return [_words(heading), *map(_words, aliases)], periods


def hours_rank(request, fields):
    if not request or not fields:
        return 0
    subject, period = request
    owners, periods = fields
    if not any(subject <= owner for owner in owners):
        return 0
    return 1 + int(bool(period and period <= periods))


def hours_hits(lexical, query, roles, scope):
    """Use the same verified schedule evidence even if a planner chose another folder."""
    request = hours_request(query)
    if not request:
        return []
    ranked = []
    chunks = getattr(lexical, "chunks", ())
    fields = getattr(lexical, "schedule_index", None)
    entries = fields.items() if fields is not None else ((i, schedule_fields(m)) for i, m in enumerate(chunks))
    roles = set(roles)
    for idx, signature in entries:
        rank = hours_rank(request, signature)
        if not rank:
            continue
        meta = chunks[idx]
        labels = meta.get("authorization") or []
        if not roles.intersection([labels] if isinstance(labels, str) else labels):
            continue
        if scope is not None and not scope.document_is_eligible(meta):
            continue
        ranked.append((rank, meta))
    ranked.sort(key=lambda pair: -pair[0])
    return [{"id": meta["chunk_id"], "metadata": meta, "score": 1.0} for _, meta in ranked[:5]]
