"""Keep pages about DAU from answering for a place or degree DAU does not have.

A reranker scores "What is the hostel fee at the Pune campus?" highly against
DAU's own hostel fee page. When a question names a campus or office in another
city, or an outside degree or branch, only passages that also name it are
evidence. A city alone is not enough: "I studied in Dubai" is about the person.
"""
import re

_NAMES = tuple(re.compile(rf"\b(?:{pattern})\b", re.I) for pattern in (
    # Degrees and diplomas DAU does not award.
    r"m\.?b\.?a", r"b\.?b\.?a", r"m\.?b\.?b\.?s", r"b\.?d\.?s", r"b\.?\s?com", r"m\.?\s?com",
    r"b\.?c\.?a", r"m\.?c\.?a", r"b\.?\s?arch", r"b\.?\s?ed", r"b\.?\s?pharm\w*|pharmacy",
    r"nursing", r"polytechnic", r"hotel\s+management",
    # Engineering branches DAU does not teach.
    r"aerospace|aeronautical", r"civil\s+eng\w*", r"mechanical\s+eng\w*", r"chemical\s+eng\w*",
    r"petroleum\s+eng\w*", r"mining\s+eng\w*", r"marine\s+eng\w*", r"textile\s+eng\w*",
    r"automobile\s+eng\w*", r"bio\s?tech(?:nology)?", r"food\s+tech(?:nology)?",
))
# DAU has one campus, in Gandhinagar.
_CITIES = tuple(re.compile(rf"\b(?:{pattern})\b", re.I) for pattern in (
    r"mumbai|bombay", r"pune", r"delhi", r"bangalore|bengaluru", r"chennai|madras",
    r"kolkata|calcutta", r"hyderabad", r"jaipur", r"surat", r"dubai", r"london", r"singapore",
))
_SITE = re.compile(r"\b(?:campus|cent(?:re|er)|office|branch|hostel|quarters)\b", re.I)


def named_outside(query):
    query = query or ""
    names = [name for name in _NAMES if name.search(query)]
    if _SITE.search(query) and re.search(r"\b(?:dau|da-?iict|university|campus)\b", query, re.I):
        names += [city for city in _CITIES if city.search(query)]
    return names


def supports(names, metadata):
    """Whether a passage mentions every outside name in the question."""
    if not names:
        return True
    text = " ".join(str(metadata.get(key) or "") for key in ("title", "h1", "h2", "h3", "text"))
    return all(name.search(text) for name in names)
