"""Detect evidence spans without deleting, rewriting, or interpreting them."""
import re
from .offset_mapper import raw_span
from .schemas import Span, OffsetMap

PATTERNS = (
    # Preserve a user's explicitly written person name through normalization and
    # rewriting. This is only a span hint; identity still requires the authorized
    # entity index or retrieval evidence downstream.
    ("person_name", re.compile(r"(?<!\w)(?:[A-Z][a-z]+(?:[-'][A-Z][a-z]+)?\s+){1,3}[A-Z][a-z]+(?:[-'][A-Z][a-z]+)?\b")),
    ("course_code", re.compile(r"\b[A-Z]{2,5}[- ]?(?!(?:19|20)\d{2}\b)\d{2,4}[A-Z]?\b")),
    ("academic_year", re.compile(r"\b(?:19|20)\d{2}\s*[-–/]\s*(?:\d{2}|(?:19|20)\d{2})\b", re.I)),
    ("date", re.compile(r"\b(?:\d{1,2}[/-]\d{1,2}[/-](?:\d{2,4})|(?:19|20)\d{2}-\d{2}-\d{2}|\d{1,2}\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{4})\b", re.I)),
    ("time", re.compile(r"\b(?:[01]?\d|2[0-3])(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)\b|\b(?:[01]?\d|2[0-3]):[0-5]\d\b", re.I)),
    ("relative_time", re.compile(r"\b(?:today|tomorrow|yesterday|tonight|kal|next\s+(?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b", re.I)),
    ("number_unit", re.compile(r"(?<!\d[-–/])\b\d+(?:\.\d+)?\s*(?:%|credits?|hours?|hrs?|minutes?|mins?|rupees?|INR|₹|days?|semesters?)\b", re.I)),
    ("numeric_constraint", re.compile(r"(?:≥|≤|>=|<=|>|<)\s*\d+(?:\.\d+)?(?:\s*(?:credits?|%|hours?|CGPA))?|\b(?:fewer\s+than|less\s+than|at\s+least|at\s+most|no\s+more\s+than)\s+\d+(?:\.\d+)?(?:\s+\w+)?", re.I)),
    ("number", re.compile(r"(?<!\w)[+-]?\d+(?:\.\d+)?(?!\w)")),
    ("quoted_text", re.compile(r"(?:(\").*?\1|(?<![A-Za-z0-9])'(?!s\b).*?(?<![A-Za-z0-9])'(?![A-Za-z0-9])|“.*?”|‘.*?’)", re.S)),
    ("reported_speech", re.compile(r"\b(?:said|says|told|reported|wrote|emailed)\b[^.!?\n]{0,240}|\baccording\s+to\b[^,;.!?\n]{0,120}", re.I)),
    ("acronym", re.compile(r"\b[A-Z]{2,10}\b")),
)

_COMMON_UPPER = {"WHAT", "IS", "THE", "AND", "FOR", "WHO", "HOW", "DO", "CAN", "MY", "IT", "HOSTEL", "FEE", "EMAIL", "ABOUT", "SHOW", "TELL", "COMPARE", "EXPLAIN"}
_QUESTION_PREFIX = re.compile(r"^(?:Who|What|Where|When|Why|How|Which|Tell|Show|Find|Is|Are|Can|Do|Does)\s+", re.I)
_PERSON_CONTEXT = re.compile(r"(?:\bwho\s+is|\bwho's|\btell\s+me\s+about|\bdr\.?|\bprof\.?|\bprofessor)\s+$", re.I)


def detect_spans(model_text: str, offsets: OffsetMap, raw: str | None = None, *, match_text: str | None = None) -> tuple[Span, ...]:
    found: list[Span] = []
    for kind, pattern in PATTERNS:
        if kind in {"acronym", "course_code", "person_name"}:
            scans = [(model_text, "model", pattern)]
            if kind == "course_code" and match_text is not None:
                scans.append((match_text, "match", re.compile(r"\b[a-z]{2,5}(?!(?:19|20)\d{2}\b)\d{2,4}[a-z]?\b")))
        else:
            scans = [(match_text if match_text is not None else model_text,
                      "match" if match_text is not None else "model", pattern)]
        for scan_text, scan_view, scan_pattern in scans:
            for match in scan_pattern.finditer(scan_text):
                surface = match.group(0)
                if kind == "acronym" and surface in _COMMON_UPPER:
                    continue
                if kind == "person_name":
                    if _QUESTION_PREFIX.match(surface) or not _PERSON_CONTEXT.search(scan_text[:match.start()]):
                        continue
                start, end = raw_span(offsets, match.start(), match.end(), view=scan_view)
                text = raw[start:end] if raw is not None else surface
                found.append(Span(start, end, kind, text))
    # Keep the most informative enclosing evidence. Generic number matches
    # inside dates/times/years/codes add noise and are not separate evidence.
    specific = [s for s in found if s.kind not in {"number", "acronym"}]
    filtered = []
    for span in found:
        if span.kind == "number" and any(s.start <= span.start and s.end >= span.end for s in specific):
            continue
        if span.kind == "number_unit" and any(s.kind == "numeric_constraint" and s.start <= span.start and s.end >= span.end for s in specific):
            continue
        if span.kind == "acronym" and any(s.start <= span.start and s.end >= span.end and s.kind in {"course_code", "academic_year", "date", "time"} for s in specific):
            continue
        filtered.append(span)
    unique = {(s.start, s.end, s.kind): s for s in filtered}
    return tuple(sorted(unique.values(), key=lambda s: (s.start, s.end, s.kind)))
