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
    r"b\.?c\.?a", r"m\.?c\.?a", r"b\.?\s?arch",
    # Not plain "bed", "nursing" or "pharmacy": those are hostel and medical words.
    r"b(?:\.\s*|\s+)ed|(?-i:BEd)|bachelor\s+of\s+education",
    r"b\.?\s?pharm\w*|(?:school|college|bachelor|degree|diploma)\s+(?:of|in)\s+pharmacy"
    r"|pharmacy\s+(?:program(?:me)?|degree|course|admissions?)",
    r"(?:school|college|bachelor|degree|diploma)\s+(?:of|in)\s+nursing|b\.?\s?sc\.?\s+nursing"
    r"|nursing\s+(?:program(?:me)?|degree|course|college|school|admissions?)",
    r"polytechnic", r"hotel\s+management",
    # Engineering branches DAU does not teach.
    r"aerospace|aeronautical", r"civil\s+eng\w*", r"mechanical\s+eng\w*", r"chemical\s+eng\w*",
    r"petroleum\s+eng\w*", r"mining\s+eng\w*", r"marine\s+eng\w*", r"textile\s+eng\w*",
    r"automobile\s+eng\w*", r"bio\s?tech(?:nology)?", r"food\s+tech(?:nology)?",
))
# DAU has one campus, in Gandhinagar.
_SITE = r"(?:campus|cent(?:re|er)|office|branch|hostel|(?:staff\s+)?quarters)"
# (the city, the city as a DAU site: "Pune campus", "campus in Pune")
_CITIES = tuple((re.compile(rf"\b(?:{pattern})\b", re.I), re.compile(
    rf"\b(?:{pattern})\s+{_SITE}\b|\b{_SITE}(?:\s+(?:in|at|of|dau))+\s+(?:{pattern})\b", re.I,
)) for pattern in (
    r"mumbai|bombay", r"pune", r"delhi", r"bangalore|bengaluru", r"chennai|madras",
    r"kolkata|calcutta", r"hyderabad", r"jaipur", r"surat", r"dubai", r"london", r"singapore",
))

# "I did bcom, can I apply for MSc IT?" states the asker's own degree. The
# question is about DAU's programme, whose page need not name every degree.
_OWN_DEGREE = re.compile(
    r"\b(?:i(?:['’]?m|['’]?ve|\s+am|\s+have)?(?:\s+(?:have|just|already|currently))?\s+"
    r"(?:did|done|completed|finished|passed|doing|pursuing|(?:in\s+)?(?:my\s+)?final\s+year(?:\s+of)?)"
    r"|(?:after|with|finished|completed)\s+my)\s+(?:my\s+|an?\s+)?$", re.I)


def _asked_about(name, query):
    return any(not _OWN_DEGREE.search(query[:match.start()]) for match in name.finditer(query))


def named_outside(query):
    query = query or ""
    names = [name for name in _NAMES if _asked_about(name, query)]
    if re.search(r"\b(?:dau|da-?iict|university|campus)\b", query, re.I):
        names += [city for city, site in _CITIES if site.search(query)]
    return names


def supports(names, metadata):
    """Whether a passage mentions every outside name in the question."""
    if not names:
        return True
    text = " ".join(str(metadata.get(key) or "") for key in ("title", "h1", "h2", "h3", "text"))
    return all(name.search(text) for name in names)
