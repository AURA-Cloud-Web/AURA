"""Compact only trusted, caller-designated evidence for a Groq retry."""
import json
import re

_DOC = re.compile(r'<doc\b[^>]*\bid="\d+"[^>]*>(.*?)</doc>', re.S)
_WORD = re.compile(r"\w+")


def _excerpt(text, terms, limit):
    if len(text) <= limit:
        return text
    # Prefer complete lines/sentences matching the question. Preserve reading
    # order and flag gaps so unrelated fragments never become one assertion.
    units = re.split(r"\n+|(?<=[.!?])\s+", text.strip())

    def relevance(i):
        words = set(_WORD.findall(units[i].casefold()))
        return len(words & terms), i == 0

    kept = set()
    for i in sorted(range(len(units)), key=relevance, reverse=True):
        if units[i] and len(units[i]) + 1 <= limit:
            kept.add(i)
            limit -= len(units[i]) + 1
    if not kept:
        return None
    lines = []
    for i in sorted(kept):
        if i and i - 1 not in kept:
            lines.append("[…]")
        lines.append(units[i])
    if len(units) - 1 not in kept:
        lines.append("[…]")
    return "\n".join(lines)


def fit_evidence(params, evidence, allowance, estimate):
    """Keep every citation ID. Decline if the fixed prompt or sources cannot fit."""
    query, context = evidence
    messages = params["messages"]
    original = messages[-1]["content"]
    if context is None:  # Structured multi-question synthesis.
        payload = json.loads(original)
        docs = payload["evidence"]
        bodies = [doc["content"] for doc in docs]

        def render(parts):
            return json.dumps({**payload, "evidence": [
                {**doc, "content": part} for doc, part in zip(docs, parts)
            ]}, ensure_ascii=False)
    else:
        if not context or original.count(context) != 1:
            return None
        bodies = _DOC.findall(context)

        def render(parts):
            values = iter(parts)

            def replace(match):
                return match[0][:match.start(1) - match.start()] + "\n" + next(values) + "\n</doc>"

            return original.replace(context, _DOC.sub(replace, context), 1)

    if not bodies or not all(isinstance(body, str) and body.strip() for body in bodies):
        return None
    terms = set(_WORD.findall(query.casefold()))
    limit = max(map(len, bodies))
    # A shared ceiling trims long passages first and leaves short ones intact.
    while limit > 80:
        limit = max(80, limit * 2 // 3)
        parts = [_excerpt(body, terms, limit) for body in bodies]
        if not all(parts):
            return None
        candidate = [*messages[:-1], {**messages[-1], "content": render(parts)}]
        size = estimate({**params, "messages": candidate})
        if size <= allowance:
            return candidate, size
    return None
