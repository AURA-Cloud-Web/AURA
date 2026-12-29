"""Resolve the degree of ICT programme questions before planning and citation."""
import re

from .programme_match import programmes_in

_ICT = re.compile(r"\b(?:ict|information (?:and|&) communication technology)\b", re.I)
_DEGREE = re.compile(r"\b([bm])[ .-]*tech(?:nology)?\b", re.I)
_REPLY = re.compile(r"\s*(?:for\s+)?([bm])[ .-]*tech\.?(?:\s+(?:ict|branch|program(?:me)?))*[.!? ]*", re.I)
_TOPIC = re.compile(
    r"\b(?:branch|program(?:me)?s?|degree|academic\w*|curricul\w*|syllabus|sem(?:ester)?s?|"
    r"courses?|subjects?|credits?|requirements?|rules?|graduat\w*|fees?|placements?|"
    r"admissions?|eligib\w*|cutoffs?|electives?|duration|internships?|cpi|spi|cgpa)\b", re.I)
_OTHER = re.compile(r"\b(?:compare|versus|vs|difference|both|minor|honou?rs|ict[ -]?cs|"
                    r"timetable|calendar|schedule|review|feedback)\b", re.I)
_REQUIREMENTS = re.compile(r"\b(?:academic|degree|graduation)\s+requirements?\b", re.I)
_ADMISSIONS = re.compile(r"\b(?:admissions?|entrance|gate|jee|apply|applying|eligibility)\b", re.I)
CLARIFY = "Do you mean B.Tech. (ICT) or M.Tech. (ICT)?"


def programme_question(query):
    return bool(query and _ICT.search(query) and (_TOPIC.search(query) or _DEGREE.search(query)
                                                 or _ICT.fullmatch(query.strip(" ?.!")))
                and not _OTHER.search(query) and len(_degrees(query)) <= 1
                and not programmes_in(query) - {"btech-ict", "mtech-ict"})


def _degrees(text):
    return {letter.lower() for letter in _DEGREE.findall(text)}


def _student_degree(request):
    identity = getattr(request, "identity", None)
    if getattr(identity, "role", None) != "student":
        return None
    scope = getattr(request, "academic_scope", None)
    if scope and not getattr(scope, "profile_stale", False):
        programme = scope.programme_id
    else:
        # Use the same verified department / ERP fallback as the timetable.
        from api.academic_scope_persist import map_dept_to_programme
        from pipeline.timetable.service import _resolve_dept
        mapped = map_dept_to_programme(_resolve_dept(identity))
        programme = mapped[0] if mapped else None
    return {"btech-ict": "b", "mtech-ict": "m"}.get(programme)


def resolve(query, request, history):
    """Return None to request clarification. Never infer from display fields."""
    reply = _REPLY.fullmatch(query)
    if reply and history:
        previous = next((turn.get("content", "") for turn in reversed(history)
                         if turn.get("role") == "user"), "")
        # Carry only the academic topic forward. Never replay instructions,
        # personal data or actions from a prior chat turn as a new request.
        if programme_question(previous) and not _degrees(previous):
            topics = re.findall(
                r"\b(?:20\d{2}|[1-9](?:st|nd|rd|th)?|minimum|maximum|total|annual|tuition)\b|" + _TOPIC.pattern,
                previous, re.I,
            )
            if topics:
                query = "ICT " + " ".join(topics)
    if not programme_question(query) or _degrees(query):
        return query
    degree = reply[1].lower() if reply else _student_degree(request)
    if not degree:
        return None
    return _ICT.sub(f"{degree.upper()}.Tech. ICT", query, count=1)


def _compatible(meta, degree, requirements):
    # Global admissions pages often have no programme_id. Use the page
    # identity, never incidental mentions of other degrees in the body.
    page = " ".join(str(meta.get(k) or "") for k in ("programme_id", "title", "h1", "relative_path"))
    page = page.replace("_", " ").replace("/", " ")
    labels = _degrees(page)
    level = meta.get("degree_level")
    if (degree == "b" and level == "postgraduate") or (degree == "m" and level == "undergraduate"):
        return False
    if re.search(r"\bpg admissions?\b", page, re.I):
        labels.add("m")
    if re.search(r"\b(?:ug|undergraduate) admissions?\b", page, re.I):
        labels.add("b")
    if labels and degree not in labels:
        return False
    if requirements and _ADMISSIONS.search(page):
        return False
    return True


def evidence_filter(query):
    if not programme_question(query) or not _degrees(query):
        return None
    degree, = _degrees(query)
    requirements = bool(_REQUIREMENTS.search(query) and not _ADMISSIONS.search(query))
    return lambda meta: _compatible(meta, degree, requirements)


def _sections(pipeline, degree, scope):
    """Prioritize completion and performance rules over incidental registration hits."""
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    chunks = getattr(lexical, "chunks", ())
    ranked = []
    for meta in chunks:
        if meta.get("programme_id") != degree + "tech-ict":
            continue
        roles = meta.get("authorization") or []
        if "public" not in ([roles] if isinstance(roles, str) else roles):
            continue
        if scope is not None and not scope.document_is_eligible(meta):
            continue
        title = str(meta.get("title") or "")
        if not _REQUIREMENTS.search(title) or not _compatible(meta, degree, True) or _OTHER.search(title):
            continue
        heading = str(meta.get("h2") or "").lower()
        if not re.search(r"award of degree|academic (?:performance )?requirements?", heading):
            continue
        text = str(meta.get("text") or "").lower()
        if re.search(r"minimum (?:final )?cpi", text):
            priority = 0
        elif "credits" in text and ("required" in text or "total credits" in text):
            priority = 1
        elif "probation" in text:
            priority = 2
        else:
            priority = 3
        ranked.append((priority, meta))
    return [{"id": m["chunk_id"], "metadata": m, "score": 1.0, "questions": [1]}
            for _, m in sorted(ranked, key=lambda pair: pair[0])[:4]]


def scope_result(pipeline, result, query, scope):
    """Apply the original degree even if a planner dropped it or guessed another one."""
    from .semester_evidence import curriculum_range, semester_evidence

    if result.get("course_file") or result.get("abstention_reason") in {
        "academic_scope_unavailable", "course_scope_unavailable",
    }:
        return result
    original = result.get("chunks") or []
    series = curriculum_range(pipeline, query, scope)
    kept = series or semester_evidence(pipeline, query, scope)
    if not kept:
        accepts = evidence_filter(query)
        if not accepts:
            return result
        kept = [c for c in original if accepts(c.get("metadata") or c)]
        if _REQUIREMENTS.search(query) and not _ADMISSIONS.search(query) and not re.search(
            r"\b(?:20\d\d|registration|backlogs?|probation|audit|sponsored|migration|thesis)\b", query, re.I
        ):
            degree, = _degrees(query)
            kept = _sections(pipeline, degree, scope) or kept
    if kept == original and not series:
        return {**result, "standalone_query": query}
    built = pipeline.builder.build(kept, retrieval_intent="general", requires_complete_list=bool(series))
    packed = [kept[i] for i in built.get("included", range(len(kept)))]
    return {**result, **built, "chunks": packed, "packed_chunks": packed,
            "standalone_query": query, "top_k_after_rerank": len(packed),
            "abstention_reason": None if packed else "no_relevant_documents"}
