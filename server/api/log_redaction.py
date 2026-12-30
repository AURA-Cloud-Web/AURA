"""Sanitize common credential fields before JSON logging and error aggregation."""
import re

_MASK = "[redacted]"
_FIELD = (
    r"(?:[\w-]+[_-])?(?:password|passwd|pwd|(?:client)?secret|(?:access|refresh|id)?token|api[_-]?key|authorization|"
    r"cookie|set-cookie|private[_-]?key|database_url|db_url|redis_url)"
)
_SENSITIVE = re.compile(_FIELD, re.I)
_ASSIGNMENT = re.compile(
    rf"""(?P<label>\b{_FIELD}["']?\s*[:=]\s*)"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:Bearer\s+|Basic\s+)?[^\s,;&}\]]+)""",
    re.I,
)
_AUTH = re.compile(r"\b(Bearer|Basic)\s+[^\s,;'\"]+", re.I)
_USERINFO = re.compile(r"(\b[a-z][\w+.-]*://)[^/\s?#]+@", re.I)
_COOKIE = re.compile(r"\b(?:set-)?cookie\s*:\s*[^\r\n]+", re.I)


def redact_text(text: str) -> str:
    text = _COOKIE.sub("Cookie: " + _MASK, text)
    text = _USERINFO.sub(r"\1" + _MASK + "@", text)
    text = _ASSIGNMENT.sub(lambda match: match["label"] + _MASK, text)
    return _AUTH.sub(r"\1 " + _MASK, text)


def redact_fields(value, depth=0):
    # Do not mutate records shared with other handlers or recurse through cycles.
    if depth > 12:
        return _MASK
    if isinstance(value, dict):
        return {str(k): _MASK if _SENSITIVE.fullmatch(str(k)) else redact_fields(v, depth + 1)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_fields(v, depth + 1) for v in value]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return redact_text(str(value))
