"""Limited, explicitly labelled support when a policy does not settle the whole dispute."""
import re

from . import outside_scope
from .relevance import _lookup_terms, _terms, subject_supported


_POLICY_SOURCE = re.compile(r"\b(?:rules?|regulations?|policy|policies|procedures?|guidelines?|sop)\b", re.I)
_POLICY_ACTION = re.compile(r"\b(?:must|shall|required|responsible|report(?:ed)?|submit|notify|contact)\b", re.I)
_POLICY_FILLER = _terms("but am also still just really already now someone something please student campus policy rules")


def partial_procedure(original, search, ranked, floor):
    """Recover limited policy context, never a verdict, from the authorized search pool."""
    terms = _lookup_terms(original) - _POLICY_FILLER
    terms = {term for term in terms if len(term) >= 3}
    if len(terms) < 3:
        return []
    constraints = original + " " + search
    outside = outside_scope.named_outside(constraints)
    identifiers = _terms(" ".join(re.findall(r"\b(?:[a-zA-Z]*\d{3,}\w*|[A-Z]{2,})\b", constraints)))
    search_terms = _lookup_terms(search)
    matches = []
    for hit in ranked:
        if hit.get("cross_score") is not None and hit["relevance_score"] < floor:
            continue
        meta = hit["metadata"]
        title = " ".join(str(meta.get(key) or "") for key in ("category", "title", "h1"))
        if not _POLICY_SOURCE.search(title) or not outside_scope.supports(outside, meta):
            continue
        body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", meta.get("text") or "", flags=re.M)
        if not _POLICY_ACTION.search(body):
            continue
        body_terms = _terms(body)
        if not identifiers <= body_terms | _terms(title):
            continue
        overlap = terms & body_terms
        if len(overlap) < max(3, len(terms) / 2) or not subject_supported(constraints, [hit]):
            continue
        # Prefer rules touching several of the planner's topic words as well.
        support = len(overlap) + len(search_terms & body_terms)
        matches.append((support, hit))
    matches.sort(key=lambda pair: pair[0], reverse=True)
    return [dict(hit, partial_procedure=True) for _, hit in matches[:2]]


def cited_policy_excerpt(query, retrieval, context):
    """Use complete public rule bullets from the sanitized context, never uncited model prose."""
    terms = _lookup_terms(query) - _POLICY_FILLER
    sources = retrieval.get("sources") or []
    # Even a normally selected document can answer only part of a dispute.
    # Recheck it against the same constraints before offering a quotation.
    for doc_id, hit in enumerate(retrieval.get("chunks", []), 1):
        if "public" not in (hit["metadata"].get("authorization") or []):
            continue
        if not hit.get("partial_procedure") and not partial_procedure(query, query, [hit], 0):
            continue
        source_index = retrieval.get("citation_map", {}).get(doc_id)
        if source_index is None or not 0 <= source_index < len(sources):
            continue
        doc = re.search(rf'<doc id="{doc_id}"[^>]*>(.*?)</doc>', context, re.S)
        if not doc:
            continue
        bullets = []
        for line in doc[1].splitlines():
            # Quote only simple, intact statements of duty. Exclude headings,
            # links, fragments and instructions with unverified contact details.
            if not re.fullmatch(r"- [^<>\[\]@|\d]{10,240}\.", line):
                continue
            if not re.search(r"\b(?:must|shall|required|responsible)\b", line, re.I):
                continue
            if terms & _terms(line):
                bullets.append(line[2:])
        # A single generic sentence can refer to an unrelated obligation.
        if len(bullets) >= 2:
            quotes = "\n\n".join(f"> {line}" for line in bullets[:2])
            return {
                "answer": "I couldn't confirm the exact outcome. These related rules may help.\n\n" + quotes,
                "sources": [sources[source_index]],
                "is_personal_data": True,
            }
