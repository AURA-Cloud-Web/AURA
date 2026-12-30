"""Collect policy facets per course before general top-k truncation."""
import re
from collections import defaultdict

from .course_codes import declared_codes, normalize_codes, referenced_codes
from .rbac import get_allowed_roles

_PATH = re.compile(r"data/academics/course policies/(winter|autumn)/(20\d\d)-\d\d/[^/]+\.md$")
_FIELDS = {
    "Evaluation": (r"assessment\w*|evaluat\w*|grad(?:ing|es?)|weight\w*|marks?", r"evaluation|grading|assessment"),
    "Reading": (r"(?:text\s*)?books?|references?|readings?|reading materials?", r"textbooks?|references?|readings?"),
    "Overview": (r"credits?|instructors?|prerequisites?|faculty", r"course overview"),
    "Outcomes": (r"outcomes?", r"course outcomes"),
    "Structure": (r"syllab\w*|topics?|contents?", r"course structure"),
}


def _extract(section, meta):
    text = re.sub(r"(?m)^(?:Faculty Name|Document Title|H[1234]):[^\n]*\n?", "", meta["text"]).strip()
    if section == "Evaluation":
        rows = [line for line in text.splitlines() if line.startswith("Component:") and "Weightage:" in line]
        if rows:
            return ("Tentative\n" if "tentative" in text.lower() else "") + "\n".join(rows)
    return text.strip("-\n ")


def policy_context(pipeline, query, role, scope):
    codes = referenced_codes(query)
    if len(codes) < 2 or re.search(r"\b(?:previous|historical|last|past|changes?|reviews?|feedback)\b", query, re.I):
        return None
    fields = [key for key, (pattern, _) in _FIELDS.items() if re.search(rf"\b(?:{pattern})\b", query, re.I)]
    if not fields:
        if not re.search(r"\b(?:course )?polic(?:y|ies)\b", query, re.I):
            return None
        fields = ["Overview", "Evaluation", "Reading"]
    years = re.findall(r"\b(20\d\d)(?:\s*[-–/]\s*(?:20)?(\d\d))?\b", query)
    seasons = set(re.findall(r"\b(?:winter|autumn)\b", query.lower()))
    if len(years) > 1 or len(seasons) > 1:
        return None
    roles = set(get_allowed_roles(role)) if role != "student" or scope is not None else {"public"}
    offerings = defaultdict(lambda: defaultdict(list))
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    for meta in getattr(lexical, "chunks", ()):
        path = meta.get("relative_path") or ""
        match = _PATH.fullmatch(path)
        if not match or meta.get("applicability_scope") != "course":
            continue
        season, year = match.groups()
        if seasons and season not in seasons:
            continue
        if years and int(year) + int(not years[0][1] and season == "winter") != int(years[0][0]):
            continue
        labels = meta.get("authorization") or []
        if not roles.intersection([labels] if isinstance(labels, str) else labels):
            continue
        if scope is not None and not scope.document_is_eligible(meta):
            continue
        for code in codes & declared_codes(meta):
            offerings[code][(year, season, path)].append(meta)
    if not offerings:
        return None
    normalized = normalize_codes(query, codes).upper()
    selected = []
    for code in sorted(offerings, key=normalized.index):
        keys = sorted(offerings[code], reverse=True)
        # Winter follows autumn within an academic year. Avoid choosing
        # between conflicting files for the same offering by filename.
        if len(keys) > 1 and keys[0][:2] == keys[1][:2]:
            return None
        year, season, _ = keys[0]
        rows = sorted(offerings[code][keys[0]], key=lambda m: m.get("start_line") or 0)
        excerpts, evidence = [], []
        for field in fields:
            candidates = [m for m in rows if re.search(_FIELDS[field][1], m.get("h2") or "", re.I)]
            if field == "Evaluation" and any("Weightage:" in m["text"] for m in candidates):
                candidates = [m for m in candidates if "Weightage:" in m["text"]]
            if field == "Reading":
                candidates = [m for m in candidates if "Tools / Computing Resources" not in m["text"]]
            parts = [_extract(field, m) for m in candidates]
            if any(parts):
                excerpts.append((field, "\n".join(dict.fromkeys(parts))))
                evidence.extend(candidates)
        if not evidence:
            continue
        header = f"{code} — {season.title()} {year}-{str(int(year)+1)[-2:]}"
        meta = {**evidence[0], "h1": header, "h2": None, "h3": None,
                "start_line": min(m["start_line"] for m in evidence),
                "end_line": max(m["end_line"] for m in evidence)}
        selected.append((meta, excerpts))
    if not selected:
        return None
    # Give every course and facet room before allocating extra references.
    for limit in (1400, 700, 400, 220):
        hits = []
        for meta, excerpts in selected:
            lines = []
            for label, body in excerpts:
                if len(body) > limit:
                    head = body[:limit].rsplit("\n", 1)[0]
                    body = head + " […]"
                lines.append(f"{label}: {body}")
            text = "\n".join(lines)
            hits.append({"id": meta["chunk_id"], "score": 1.0,
                         "metadata": {**meta, "text": text, "core_text": text}})
        built = pipeline.builder.build(hits, requires_complete_list=True)
        # The builder can include only the head of the last document.
        if len(built["included"]) == len(hits) and all(
            all(f"{label}:" in built["evidence_texts"][i] for label, _ in excerpts)
            for i, (_, excerpts) in enumerate(selected, 1)
        ):
            return {**built, "chunks": hits, "packed_chunks": hits, "standalone_query": query,
                    "plan": {"intent": "comparison", "requires_complete_list": True,
                             "course_policy_comparison": True}}
    return None
