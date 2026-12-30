"""Visible, non-blocking diagnostics for answers with unverifiable claims."""
import re
from decimal import Decimal

_DOC = re.compile(r'<doc\b[^>]*\bid="(\d+)"[^>]*>(.*?)</doc>', re.DOTALL | re.IGNORECASE)
_MONTHS = ("january", "february", "march", "april", "may", "june", "july",
           "august", "september", "october", "november", "december")
_MONTH = "(?:" + "|".join(month + "|" + month[:3] for month in _MONTHS) + ")"
_DATE = re.compile(r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4}|"
                   r"\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"(?:\s*,?\s*\d{4})?|"
                   + _MONTH + r"\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?)\b", re.I)
_AMOUNT = re.compile(r"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*(?:\.\d+)?)(?:\s*(lakh|lac|crore|k)\b)?|"
                     r"\b(\d[\d,]*(?:\.\d+)?)\s*(rupees|lakh|lac|crore)\b", re.I)

# These are server-authored notices, not model claims. Keep them shared with
# the graph finalizer, caches and history hygiene.
TRUNCATED_NOTICE = (
    "\n\n_This answer reached the output token limit and may be incomplete. "
    "Also check the cited sources below — click any citation to view full details, "
    "or ask about one part at a time._"
)
TRUNCATED_NO_SOURCES_NOTICE = (
    "\n\n_This answer reached the output token limit and may be incomplete. "
    "Try asking about one part at a time._"
)


def is_incomplete_reply(answer: str) -> bool:
    return any(notice.strip() in answer for notice in (
        TRUNCATED_NOTICE, TRUNCATED_NO_SOURCES_NOTICE,
    ))


MISSING_CITATIONS_NOTICE = (
    "\n\n_Caution: This answer did not cite a university source. "
    "Verify its claims with the relevant university office._"
)
UNSUPPORTED_FIGURES_NOTICE = (
    "\n\n_Caution: Some figures or dates in this answer could not be matched "
    "to the cited sources. Derived totals may also trigger this check; "
    "confirm fees and deadlines with the relevant university office._"
)


def document_bodies(context: str, cited_ids: set[int]) -> str:
    return "\n".join(body for doc_id, body in _DOC.findall(context)
                     if int(doc_id) in cited_ids)


def document_ids(context: str) -> set[int]:
    return {int(doc_id) for doc_id, _ in _DOC.findall(context)}


def _date_key(value: str) -> tuple:
    numbers = [int(n) for n in re.findall(r"\d+", value)]
    month = next((i for i, name in enumerate(_MONTHS, 1)
                  if re.search(r"\b" + name[:3], value.lower())), None)
    if month:
        return (numbers[-1] if len(numbers) > 1 else None, month, numbers[0])
    if value[:4].isdigit() and value[4:5] == "-":
        return tuple(numbers)
    return (numbers[2], numbers[1], numbers[0])


def unsupported_dates(answer: str, evidence: str) -> bool:
    dates = {_date_key(match.group()) for match in _DATE.finditer(evidence)}
    return any(_date_key(match.group()) not in dates for match in _DATE.finditer(answer))


def unsupported_amounts(answer: str, evidence: str) -> bool:
    def amounts(text):
        values = set()
        for match in _AMOUNT.finditer(text):
            number, unit = (match[1] or match[3]), (match[2] or match[4] or "").lower()
            multiplier = {"lakh": 100000, "lac": 100000, "crore": 10000000, "k": 1000}.get(unit, 1)
            values.add(Decimal(number.replace(",", "")) * multiplier)
        return values
    return bool(amounts(answer) - amounts(evidence))


def needs_citation_notice(answer: str) -> bool:
    body = answer.strip().lower()
    return bool(body) and not re.fullmatch(r"[^.!?]+\?", body) and not body.startswith((
        "i could not find", "i cannot find", "no information", "the documents do not specify",
        "the source does not specify", "the information is not available",
    ))
