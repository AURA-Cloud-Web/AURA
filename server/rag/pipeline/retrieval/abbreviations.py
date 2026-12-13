"""Identify explicit abbreviation definitions without a dictionary of campus terms."""
import re

_QUERY = re.compile(
    r"(?:what does ([a-z][a-z-]{1,11}) stand for|what is the full form of ([a-z][a-z-]{1,11})"
    r"|what is ([a-z][a-z-]{1,11}) short for)(?: at (?:DAU|DA-IICT))?\s*\??", re.I
)
_BARE_QUERY = re.compile(
    r"(?i:what\s+(?:is|are)(?:\s+(?:the|a|an))?\s+)([A-Z][A-Z-]{1,11})(?i:\s+at\s+(?:DAU|DA-IICT))?\s*\??"
)
_PARENS = re.compile(r"\(([^()\n]{2,120})\)")
_WORD = re.compile(r"[A-Za-z]+(?:\.[A-Za-z]+)*")
_CONNECTORS = {"a", "an", "of", "and", "the", "for", "in", "on", "to"}


def requested_abbreviation(query):
    text = query.strip()
    match = _QUERY.fullmatch(text) or _BARE_QUERY.fullmatch(text)
    return next(group.upper() for group in match.groups() if group) if match else None


def definitions(text):
    for match in _PARENS.finditer(text):
        inside = match[1]
        before = text[max(0, match.start() - 160):match.start()].split('\n')[-1].rstrip()
        if re.fullmatch(r"[A-Z][A-Z-]{1,11}", inside):
            key = inside
            words = _WORD.findall(before)
            suffix = True
        else:
            token = re.search(r"\b([A-Z][A-Z-]{1,11})$", before)
            if not token:
                continue
            key = token[1]
            words = _WORD.findall(inside)
            suffix = False
        letters = key.replace('-', '')
        for significant in (words, [w for w in words if w.lower() not in _CONNECTORS]):
            span = significant[-len(letters):] if suffix else significant
            if len(span) >= 2 and ''.join(w[0].upper() for w in span) == letters:
                yield key
                break
