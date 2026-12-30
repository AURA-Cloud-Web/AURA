"""Join registration eligibility and linked backlog rules within one applicable policy."""
import re

from .programme_match import programmes_in


def registration_request(query):
    text = (query or "").lower()
    return bool(
        text.count("?") <= 1
        and re.search(r"\b(?:back[ -]?logs?|probation|fail(?:ed|ing)?(?! to )|f grade|grade f|"
                  r"(?:didn['’]t|did not|haven['’]t|not) (?:pass|clear)(?:ed)?)\b", text)
        and re.search(r"\b(?:register(?:ing)?|registration|enrol(?:l)?(?:ing|ment)?|"
                      r"(?:take|add|attend) (?:all|my|the|next)|full (?:course )?load)\b", text)
        and re.search(r"\b(?:sem(?:ester)?s?\d*|courses?|subjects?|credits?|electives?|coursework|load)\b", text)
        and not re.search(r"\b(?:summer|admissions?|exams?|placements?|internships?|scholarships?|portal|payment|admit card|fees?|"
                          r"prerequisites?|compare|versus|vs|minor|honou?rs|20\d\d|[a-z]{2,4}\d{3})\b", text)
    )


def registration_context(pipeline, query, scope):
    if not registration_request(query) or not scope or getattr(scope, "profile_stale", False):
        return None
    programme = scope.programme_id
    if not programme or programmes_in(query) - {programme}:
        return None
    if re.search(r"\b(?:m[ .-]*(?:tech|sc|des)|ph\.?d|pg|ict-cs)\b", query, re.I) and programme.startswith("btech"):
        return None
    if re.search(r"\bict\b", query, re.I) and "ict" not in programme:
        return None

    policies = {}
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    for meta in getattr(lexical, "chunks", ()):
        if meta.get("programme_id") != programme or meta.get("applicability_scope") != "curriculum":
            continue
        roles = meta.get("authorization") or []
        path = meta.get("relative_path")
        if (not path or meta.get("is_latest") is False or not scope.document_is_eligible(meta)
                or "public" not in ([roles] if isinstance(roles, str) else roles)):
            continue
        heading = (meta.get("h3") or "").lower()
        text = (meta.get("text") or "").lower()
        if "registration" in heading and "eligib" in heading and "backlog" in text:
            section = "registration"
        elif "repeat" in heading and "fail" in heading and "backlog" in text:
            section = "repeat"
        elif "backlog" in heading and "regular semester" in text:
            section = "backlog"
        elif "regular semester" in heading and "course load" in (meta.get("h2") or "").lower():
            section = "load"
        else:
            continue
        policies.setdefault(path, {}).setdefault(section, []).append(meta)

    eligible = [policy for policy in policies.values() if "registration" in policy]
    if len(eligible) != 1 or "repeat" not in eligible[0]:
        return None
    rows = [m for section in ("registration", "repeat", "backlog", "load")
            for m in eligible[0].get(section, [])]
    hits = [{"id": m["chunk_id"], "metadata": m, "score": 1.0, "questions": [1]} for m in rows]
    built = pipeline.builder.build(hits, retrieval_intent="general", requires_complete_list=True)
    if len(built["included"]) != len(hits) or any(
        m["text"].strip() not in built["evidence_texts"].get(i, "") for i, m in enumerate(rows, 1)
    ):
        return None
    return {**built, "chunks": hits, "packed_chunks": hits, "standalone_query": query,
            "top_k_after_rerank": len(hits), "plan": {"intent": "eligibility", "guidance": "procedure"}}
