"""Balance public catalogue and admission evidence across named programmes."""
from collections import defaultdict
import re

from .programme_match import programme_spans, programmes_in

_FACETS = {
    "Admission eligibility": r"eligibility(?: criteria)?|admission(?:s| requirements?)?|entry requirements?|qualifications?",
    "Duration": r"duration|length|how long",
    "Curriculum": r"curricul(?:um|a)|syllabus|(?:program(?:me)?|course) structure|coursework|subjects?",
}
_DURATION = re.compile(r"\b(?:one|two|three|four|five|six|\d+)[ -]+(?:years?|semesters?)\b", re.I)
_STRUCTURE = re.compile(r"\b(?:(?:program(?:me)?|credit|course) structure|curriculum|core courses|elective courses|internships?)\b", re.I)


def _request(query):
    if not query or len(query) > 400 or not re.search(r"\b(?:compare|comparison|differences?|vs|versus|differ)\b", query, re.I):
        return None
    spans = programme_spans(query)
    if not 2 <= len(spans) <= 3:
        return None
    targets = {}
    for start, end in spans:
        name = query[start:end]
        ids = programmes_in(name)
        if len(ids) != 1:
            return None
        targets[next(iter(ids))] = name
    if len(targets) != len(spans):
        return None
    for start, end in reversed(spans):
        query = query[:start] + " " + query[end:]
    facets = []
    for label, pattern in _FACETS.items():
        query, count = re.subn(rf"\b(?:{pattern})\b", " ", query, flags=re.I)
        if count:
            facets.append(label)
    # Unsupported qualifiers (year, domicile, personal eligibility, extra
    # questions) must stay with the general planner.
    allowed = set(("what s the is are do does how please compare comparison difference differences vs versus "
                   "differ between from and with in terms of for their including respect to").split())
    if not facets or set(re.findall(r"\w+", query.casefold())) - allowed:
        return None
    return targets, facets


def _schedule(page):
    """Use a continuous published sequence only as evidence of the listed span."""
    from .semester_evidence import _number

    for unit in ("Year", "Semester"):
        headings = {}
        for m in page:
            match = re.match(rf"{unit}[ –-]+([ivx]+|\d+)\b", m.get("h3") or "", re.I)
            if match and (number := _number(match[1])):
                headings.setdefault(number, m)
        if len(headings) >= 2 and set(headings) == set(range(1, len(headings) + 1)):
            ordered = [headings[n] for n in sorted(headings)]
            meta = {**ordered[0], "end_line": ordered[-1].get("end_line")}
            return meta, "Published schedule headings (not a registration minimum): " + " / ".join(
                m["h3"] for m in ordered)
    return None


def _candidates(chunks, targets):
    pages = defaultdict(list)
    for m in chunks:
        path = m.get("relative_path") or ""
        if not path.startswith(("data/academics/programs_of_study/", "data/admissions/")):
            continue
        roles = m.get("authorization") or []
        if "public" not in ([roles] if isinstance(roles, str) else roles) or m.get("is_latest") is False:
            continue
        if m.get("text") and m.get("chunk_id"):
            pages[path].append(m)
    for path, page in pages.items():
        title = page[0].get("title") or ""
        admissions = path.startswith("data/admissions/")
        ids = programmes_in(title)
        if admissions and not ids:
            # A shared admissions page must explicitly list the programme.
            for m in page:
                if re.search(r"\b(?:intake|programmes?|programs?|seats?)\b", m.get("h2") or "", re.I):
                    ids.update(programmes_in(m["text"]))
        elif len(ids) != 1:
            continue
        for key in ids.intersection(targets):
            if not admissions and (schedule := _schedule(page)):
                yield key, "Duration", (1, 0), *schedule
            for m in page:
                section = " ".join(m.get(k) or "" for k in ("h2", "h3"))
                body = re.sub(r"^(?:Document Title|H[1-6]): .*\n", "", m["text"], flags=re.M).strip()
                if admissions or re.search(r"\bentry requirements?\b", section, re.I):
                    if not re.search(r"\b(?:eligibility|entry requirements?|educational qualifications?)\b", section, re.I):
                        continue
                    if not re.search(r"\b(?:qualifying|degree|passed|marks|class xii|bachelor)\b", body, re.I):
                        continue
                    priority = (0 if admissions else 1, 0 if "all india" in title.casefold() else 1,
                                "faq" in section.casefold(),
                                "educational" not in section.casefold())
                    paragraph = body.split("\n\n")[0]
                    yield key, "Admission eligibility", priority, m, paragraph if len(paragraph) > 120 else body
                elif not re.search(r"\b(?:honou?rs|minor|admission|outcomes)\b", section, re.I):
                    if _DURATION.search(body) and re.search(r"overview|duration", (m.get("h1") or "") + section, re.I):
                        line = next(line for line in body.splitlines() if _DURATION.search(line))
                        yield key, "Duration", (0, len(body)), m, line
                    if (_STRUCTURE.search(section) and len(body) > 95
                            and not re.fullmatch(r"semester[ -]+[ivx0-9]+", m.get("h3") or "", re.I)):
                        summary = bool(re.search(r"total (?:course )?credits|credits.*coursework", body, re.I))
                        category = bool(re.search(r"core courses|elective courses|internships?", m.get("h3") or "", re.I))
                        yield key, "Curriculum", (0 if summary else 1 if category else 2,), m, body


def comparison_context(pipeline, query):
    request = _request(query)
    if not request:
        return None
    targets, facets = request
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    buckets = defaultdict(list)
    for key, label, priority, meta, text in _candidates(getattr(lexical, "chunks", ()), targets):
        buckets[key, label].append((priority, meta, text))
    hits, extras = [], []
    for label in facets:
        for key, name in targets.items():
            choices = sorted(buckets[key, label], key=lambda c: c[0])
            if not choices:
                return None
            best, source, _ = choices[0]
            seen = set()
            for priority, meta, body in choices:
                if priority != best or meta["relative_path"] != source["relative_path"]:
                    continue
                heading = re.search(r"^H4: (.+)$", meta["text"], re.M)
                section = heading[1] if heading else meta.get("h3")
                if section in seen or len(seen) >= 4:
                    continue
                prefix = f"{name} — {label} ({meta['title']})"
                if section:
                    prefix += " — " + section
                text = prefix + "\n" + body
                (extras if seen else hits).append({
                    "id": meta["chunk_id"], "score": 1.0, "questions": [1],
                    "metadata": {**meta, "text": text, "core_text": text,
                                 "context_before": "", "context_after": ""},
                })
                seen.add(section)
                if label == "Duration" or (label == "Admission eligibility" and not heading):
                    break
    # Prioritize one passage per requested programme and facet before
    # supplementary examples. Never replace retrieval with a one-sided answer.
    candidates = hits + extras
    built = pipeline.builder.build(candidates, retrieval_intent="general", requires_complete_list=True)
    if built["included"][:len(hits)] != list(range(len(hits))) or any(
        hit["metadata"]["text"] not in built["evidence_texts"].get(i, "")
        for i, hit in enumerate(hits, 1)
    ):
        return None
    packed = [candidates[i] for i in built["included"]]
    return {**built, "chunks": packed, "packed_chunks": packed, "standalone_query": query,
            "top_k_after_rerank": len(packed), "plan": {"intent": "comparison", "requires_complete_list": True}}
