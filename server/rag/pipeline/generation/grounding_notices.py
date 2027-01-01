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

_BARE_NUMBER = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?![\d,])|(?<![\d.,/-])\d{2,}(?:\.\d+)?(?![\d,/-])")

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


def document_labels(context: str, cited_ids: set[int]) -> str:
    """Titles and rule years the model was shown, which an answer may repeat."""
    labels = []
    for tag in re.findall(r"<doc\b[^>]*>", context, re.I):
        number = re.search(r'\bid="(\d+)"', tag)
        if number and int(number[1]) in cited_ids:
            labels += re.findall(r'\b(?:title|rule_year|section)="([^"]*)"', tag)
    return "\n".join(labels)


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


_RANGE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:-|–|—|to|and|&)\s*(\d{1,2})(?:st|nd|rd|th)?\s+(" + _MONTH + r")\b((?:\s*,?\s*\d{4})?)", re.I)
_RANGE_AFTER = re.compile(r"\b(" + _MONTH + r")\s+(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\b(?!\s+" + _MONTH + r")((?:\s*,?\s*\d{4})?)", re.I)


def normal_dates(text: str) -> str:
    """Write "2-Dec-2026", "02.12.2026" and "2-5 December 2026" as plain dates."""
    text = re.sub(r"\b(\d{1,2})-(" + _MONTH + r")-(\d{4})\b", r"\1 \2 \3", text, flags=re.I)
    text = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", r"\1/\2/\3", text)
    text = re.sub(r"\bmay(?=\s+\d)", "might", text)  # "a group may 2 ..." is a verb.
    text = _RANGE.sub(r"\1 \3\4 to \2 \3\4", text)
    return _RANGE_AFTER.sub(r"\2 \1\4 to \3 \1\4", text)


def unsupported_dates(answer: str, evidence: str) -> bool:
    evidence = normal_dates(evidence)
    dates = {_date_key(match.group()) for match in _DATE.finditer(evidence)}
    days = {key[1:] for key in dates}
    undated = {key[1:] for key in dates if key[0] is None}

    def supported(key):
        # A missing year is not a wrong one. Two different years are.
        return key in dates or (key[1:] in days if key[0] is None else key[1:] in undated)
    return any(not supported(_date_key(match.group())) for match in _DATE.finditer(normal_dates(answer)))


def unsupported_amounts(answer: str, evidence: str) -> bool:
    def amounts(text):
        values = set()
        for match in _AMOUNT.finditer(text):
            number, unit = (match[1] or match[3]), (match[2] or match[4] or "").lower()
            multiplier = {"lakh": 100000, "lac": 100000, "crore": 10000000, "k": 1000}.get(unit, 1)
            values.add(Decimal(number.replace(",", "")) * multiplier)
        return values
    # A fee table puts the currency in its heading, so the cell is a bare number.
    bare = {Decimal(number.replace(",", "")) for number in _BARE_NUMBER.findall(evidence)}
    return bool(amounts(answer) - amounts(evidence) - bare)


def needs_citation_notice(answer: str) -> bool:
    body = answer.strip().lower()
    return bool(body) and not re.fullmatch(r"[^.!?]+\?", body) and not body.startswith((
        "i could not find", "i cannot find", "no information", "the documents do not specify",
        "the source does not specify", "the information is not available",
    ))


def without_scaled_amounts(text: str) -> str:
    """"1.05 lakh" is compared as 1,05,000 by unsupported_amounts, not digit by digit."""
    return re.sub(r"\d[\d,]*(?:\.\d+)?\s*(?:lakh|lac|crore)s?\b", "", text, flags=re.I)
