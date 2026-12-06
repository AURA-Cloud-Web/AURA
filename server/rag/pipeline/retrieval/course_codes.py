"""Match catalogue identifiers across display spellings without changing source text."""
import re

# Use horizontal whitespace so codes cannot be assembled across lines in a table.
_CODE = re.compile(r"\b([a-z]{2,5})[ \t]*[-‐‑–]?[ \t]*(\d{3,4})\b", re.I | re.ASCII)


def declared_codes(metadata):
    """A structured field can hold one code, cross-listed codes, or a legacy list."""
    raw = metadata.get("course_code") or ""
    values = raw if isinstance(raw, list) else [raw]
    codes = set()
    for value in values:
        for part in re.split(r"[/,;]", str(value)):
            match = _CODE.fullmatch(part.strip())
            if match:
                codes.add(match[1].upper() + match[2])
    return codes


def normalize_codes(text, known):
    """Join variants only for known codes, leaving ordinary phrases like 'in 2026' alone."""
    if not known:
        return text

    def replace(match):
        code = match[1].upper() + match[2]
        return code if code in known else match[0]
    return _CODE.sub(replace, text)


def referenced_codes(question, known=()):
    codes = set()
    for match in _CODE.finditer(question):
        code = match[1].upper() + match[2]
        # Do not turn quantity phrases or a free-standing year into identifiers.
        if code not in known and any(c.isspace() for c in match[0]):
            if match[1].lower() in {"for", "of", "in", "at", "by", "over", "than", "from", "to", "about"}:
                continue
            if re.fullmatch(r"(?:19|20)\d{2}", match[2]):
                continue
        codes.add(code)
    return codes
