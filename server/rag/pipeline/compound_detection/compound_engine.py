"""Conservative, deterministic compound-query analysis (Node 5)."""
from __future__ import annotations

import re
from typing import Any

from .schemas import ClauseCandidate, ClauseRelationship, CompoundAnalysis, ConstraintReference
from .result_validator import validate_analysis

_CONNECTORS = {
    "and": "PARALLEL", "also": "PARALLEL", "as well as": "PARALLEL",
    "then": "SEQUENCE", "after that": "SEQUENCE", "before": "SEQUENCE",
    "but": "CONTRAST", "however": "CONTRAST", "instead": "CONTRAST",
    "bas": "CONTRAST", "ફક્ત": "CONTRAST",
    "if": "CONDITION", "unless": "CONDITION", "only if": "CONDITION",
    "or": "ALTERNATIVE", "either": "ALTERNATIVE",
    "और": "PARALLEL", "तथा": "PARALLEL", "एवं": "PARALLEL", "फिर": "SEQUENCE",
    "लेकिन": "CONTRAST", "पर": "CONTRAST", "किंतु": "CONTRAST", "मगर": "CONTRAST",
    "अगर": "CONDITION", "या": "ALTERNATIVE",
    "અને": "PARALLEL", "તેમજ": "PARALLEL", "તથા": "PARALLEL", "પછી": "SEQUENCE",
    "પરંતુ": "CONTRAST", "પણ": "CONTRAST", "જો": "CONDITION", "અથવા": "ALTERNATIVE",
    "aur": "PARALLEL", "phir": "SEQUENCE", "lekin": "CONTRAST", "magar": "CONTRAST",
    "agar": "CONDITION", "ya": "ALTERNATIVE",
    "ane": "PARALLEL", "pan": "CONTRAST", "pachhi": "SEQUENCE",
}
_ACTION = re.compile(r"\b(show|find|tell|explain|compare|list|check|get|give|add|set|create|send|sync|delete|move|book|remind|read|calculate|identify|draft|summarize|propose|suggest|email|cancel|view|display|what|when|where|who|how|is|are|do|does|can|dikhao|dikha|batavo|batao|samjavo)\b|કહો|બતાવો|શું|बताओ|क्या|दिखाओ|કરો", re.I)
_INFORMATION_GOAL = re.compile(r"^\s*(?:who|what|where|when|why|how|which|is|are|do|does|can)\b", re.I)
# SOV clause-final interrogatives and predicates in Gujarati, Hindi, Hinglish, and Romanized Gujarati.
_SOV_PREDICATE = re.compile(
    r"\b(?:ketli|ketlo|ketlu|ketla|kyare|kya|kyaa|kitni|kitna|kitne|kab|kahan|kaha|kaise|kaun|shu|che|chhe|hai|hain|hoga|hogi|honge|milega|milegi|chahiye|kare|karo|batao|batavo|dikhao|samjavo)\b"
    r"|કેટલી|કેટલો|કેટલું|કેટલા|ક્યારે|ક્યાં|કેવી|કેવું|શું|છે|આવશે|મળશે|કહો|બતાવો|કરો"
    r"|कितनी|कितना|कितने|कब|कहाँ|कहां|कैसे|कौन|क्या|है|हैं|होगी|होगा|मिलेगा|मिलेगी|चाहिए|बताओ|दिखाओ|करो",
    re.I,
)
_SOV_FINITE_PREDICATE = re.compile(
    r"\b(?:che|chhe|hai|hain|hoga|hogi|honge|milega|milegi|kare|karo|batao|batavo|dikhao)\b"
    r"|છે|આવશે|મળશે|કહો|બતાવો|કરો|है|हैं|होगी|होगा|मिलेगा|मिलेगी|बताओ|दिखाओ|करो|सकते|सकती",
    re.I,
)
_COMPARISON_GUARD = re.compile(r"\b(?:compare|comparison|difference(?:s)?\s+between|versus|vs\.?|tulna)\b|સરખામણી|तुलना", re.I)
_NEGATION = re.compile(r"\b(don't|do not|never|cannot|can't|mustn't|no need to|not|mat karo|mat|मत करो|मत|न करो)\b|નહીં|નહિ|नहीं|ન કરો", re.I)
_QUOTE = re.compile(r"(['\"]).*?\1|“.*?”|‘.*?’")
_RANGE = re.compile(r"\bbetween\b[^,;?\n]{0,80}?\band\b[^,;?\n]{0,80}?(?:am|pm|\d)\b"
    r"|\bgreater than\b[^,;?\n]{0,80}?\band\b[^,;?\n]{0,80}?\bless than\b[^,;?\n]*", re.I)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value)) if value is not None else ""


def _protected(query: str, processed: Any) -> list[tuple[int, int]]:
    spans = []
    for span in (_get(processed, "protected_spans", ()) or ()):
        a, b = _get(span, "start", -1), _get(span, "end", -1)
        if isinstance(a, int) and isinstance(b, int) and 0 <= a < b <= len(query):
            spans.append((a, b))
    spans.extend(m.span() for m in _QUOTE.finditer(query))
    spans.extend(m.span() for m in _RANGE.finditer(query))
    return spans


def _inside(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in spans)


def _is_prohibited_clause(text: str) -> bool:
    """Negate an operation without confusing an excluded target with negation."""
    if re.search(r"\bnot\s+(?:IT-?\d{3,4}|CSE|ICT|ECE)\b", text, re.I):
        return False
    neg = _NEGATION.search(text)
    if not neg:
        return False
    if _ACTION.search(text[neg.end():]):
        return True
    return bool((_ACTION.search(text[:neg.start()]) or re.search(r"સિંક|ડિલીટ|કેલેન્ડર", text[:neg.start()])) and re.search(r"mat karo|ન કરો", text, re.I))


def accept_boundary(*, connector_detected: bool, outside_protected_span: bool,
                    left_goal_supported: bool, right_goal_supported: bool,
                    scope_resolved: bool) -> bool:
    """Explicit boundary gate, exposed for white-box MC/DC verification."""
    return (connector_detected and outside_protected_span and left_goal_supported
            and right_goal_supported and scope_resolved)


def _boundaries(query: str, protected: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    # Sentence punctuation and newline delimiters retain raw offsets.
    for m in re.finditer(r"[?;!\n]+", query):
        tail = query[m.end():]
        if not _inside(m.start(), protected) and (_ACTION.search(tail) or re.search(r"[\u0900-\u097f\u0a80-\u0aff]", tail)):
            found.append((m.start(), m.end(), "PARALLEL"))
    # Commas are boundaries only when followed by a fresh request marker
    # AND preceded by an existing goal/action (avoiding splits after introductory prepositional phrases).
    for m in re.finditer(r",\s*(?=(?:and\s+|then\s+)?(?:show|find|explain|compare|add|tell|what|when|check|list)\b)", query, re.I):
        if not _inside(m.start(), protected):
            left = query[:m.start()].rstrip()
            if (
                _ACTION.search(left)
                or _SOV_PREDICATE.search(left)
                or re.search(r"\b(?:before|after)\s+\w+ing\b", left, re.I)
            ):
                rel = "SEQUENCE" if re.search(r"\b(?:before|then)\b", query[:m.end() + 6], re.I) else "PARALLEL"
                found.append((m.start(), m.end(), rel))
    for m in re.finditer(r",\s*(?=(?:bas|ફક્ત)\b)", query, re.I):
        if not _inside(m.start(), protected):
            left = query[:m.start()].rstrip()
            if _ACTION.search(left) or _SOV_PREDICATE.search(left):
                found.append((m.start(), m.end(), "CONTRAST"))
    is_comparison_query = bool(_COMPARISON_GUARD.search(query))
    for word in sorted(_CONNECTORS, key=len, reverse=True):
        # Use whitespace/punctuation boundaries for Indic scripts so combining matras do not break \w checks.
        if re.search(r"[\u0900-\u097f\u0a80-\u0aff]", word):
            pat = r"(?<!\S)" + re.escape(word) + r"(?!\S)"
        else:
            pat = r"(?<!\w)" + re.escape(word) + r"(?!\w)"
        for m in re.finditer(pat, query, re.I):
            if _inside(m.start(), protected): continue
            left, right = query[:m.start()].rstrip(), query[m.end():].lstrip()
            if word.lower() == "and" and re.match(r"then\b", right, re.I):
                continue
            # Connectors require evidence of a second request/action. Facet lists remain one goal.
            starts_goal = bool(_ACTION.match(right)) or bool(re.match(r"(?:then\s+)?(?:add|set|create|send|sync|delete|move|book|remind|show|find|explain|compare|check|read|calculate|identify|draft|summarize|propose|suggest|email|view)\b", right, re.I))
            # Elliptical list: “show my timetable and attendance” has two targets
            # under one shared verb, while ordinary noun lists stay protected.
            starts_goal |= bool(re.match(r"(?:my |the )?(?:attendance|profile|timetable|hostel fee|exam schedule|library hours|grading policy|attendance policy)\b", right, re.I) and re.search(r"\b(show|find|tell|what|check|list|give)\b", left, re.I))
            # A multilingual noun alternative can share one clause-final
            # predicate. Do not split solely on interrogative quantities.
            if (_CONNECTORS[word] == "ALTERNATIVE" and not starts_goal
                    and _SOV_PREDICATE.search(left) and _SOV_PREDICATE.search(right)
                    and not _ACTION.search(left) and not _SOV_FINITE_PREDICATE.search(left)):
                continue
            # SOV multilingual clauses (Gujarati, Hindi, Hinglish, Romanized Gujarati):
            # the interrogative/predicate appears at the end of each clause rather than the start.
            if not is_comparison_query and _SOV_PREDICATE.search(right):
                starts_goal = True
            has_prior_goal = bool(_ACTION.search(left) or (not is_comparison_query and _SOV_PREDICATE.search(left)))
            if accept_boundary(connector_detected=True, outside_protected_span=True,
                               left_goal_supported=has_prior_goal, right_goal_supported=starts_goal,
                               scope_resolved=True):
                found.append((m.start(), m.end(), _CONNECTORS[word]))
    found.sort()
    return [x for i, x in enumerate(found) if i == 0 or x[0] >= found[i-1][1]]


def _analyze_compound_query(processed_query: Any, selected_context: Any = None, precheck_result: Any = None) -> CompoundAnalysis:
    """Return offset-preserving decomposition hints without rewriting the query."""
    query = str(_get(processed_query, "raw_query", "") or _get(processed_query, "query", ""))
    if not query and isinstance(processed_query, str): query = processed_query
    if not query:
        return CompoundAnalysis("UNCERTAIN", None, query, requires_semantic_resolution=True, degraded=True, reason_codes=("MISSING_QUERY",))
    terminal = _enum(_get(precheck_result, "status"))
    # Missing write arguments can depend on a preceding read. Keep the
    # clarification mandatory, but retain both clauses for downstream planning.
    argument_gap = terminal == "clarification" and _get(precheck_result, "reason_codes") == ("CALENDAR_ARGUMENTS_INCOMPLETE",)
    if terminal and terminal not in {"ok", "none", ""} and not argument_gap:
        return CompoundAnalysis("SINGLE", False, query, terminal_status=terminal, requires_semantic_resolution=False,
                                requires_clarification=terminal == "clarification", degraded=bool(_get(precheck_result, "degraded", False)),
                                reason_codes=tuple(_get(precheck_result, "reason_codes", ()) or ()) + ("UPSTREAM_TERMINAL",))

    protected = _protected(query, processed_query)
    context_gaps = tuple(_get(selected_context, "unresolved_references", ()) or ())
    context_scope = tuple(_get(selected_context, "academic_scope", ()) or ())
    context_unresolved = bool(context_gaps) or bool(_get(selected_context, "degraded", False))
    boundaries = _boundaries(query, protected)
    if len(boundaries) > 15:
        return CompoundAnalysis("UNCERTAIN", None, query, requires_semantic_resolution=True,
                                degraded=True, reason_codes=("CANDIDATE_LIMIT_EXCEEDED",))
    cuts = [(a, b, rel) for a, b, rel in boundaries]
    clauses: list[ClauseCandidate] = []
    upstream_actions = tuple(_get(precheck_result, "action_candidates", ()) or ())
    start = 0
    incoming: list[tuple[int, str]] = []
    for a, b, rel in cuts + [(len(query), len(query), "")]:
        left = query[start:a]
        trim_left = len(left) - len(left.lstrip()); trim_right = len(left.rstrip())
        if trim_right > trim_left:
            s, e = start + trim_left, start + trim_right
            raw = query[s:e]
            scoped_actions = tuple(x for x in upstream_actions
                                   if _get(x, "start", -1) < e and _get(x, "end", -1) > s)
            route = _enum(_get(precheck_result, "route_hint", "unknown"))
            targets = [x.surface for x in (_get(processed_query,"aliases",()) or ()) if s <= x.start < e]
            targets.extend(m.group(0) for m in re.finditer(r"\b(?:IT-?\d{3,4}|CSE|ICT|ECE|PCA|LDA)\b", raw, re.I))
            if re.search(r"\b(it|that|there|its)\b", raw, re.I):
                targets.extend(str(_get(scope, "value", "")) for scope in context_scope if _get(scope, "value", ""))
            targets.extend(str(_get(x, "target", "")) for x in scoped_actions if _get(x, "target", ""))
            clauses.append(ClauseCandidate(f"C{len(clauses)+1}", s, e, raw,
                "action" if scoped_actions or (_ACTION.search(raw) and not _INFORMATION_GOAL.search(raw)) else "information",
                route_hint=_enum(_get(scoped_actions[0], "action", route)) if scoped_actions else route,
                target_refs=tuple(dict.fromkeys(targets)),
                polarity="prohibited" if _is_prohibited_clause(raw) else "affirmed",
                constraint_ids=tuple(f"N2:ACTION:{i}" for i,x in enumerate(_get(processed_query,"constraints",()) or ()) if s <= _get(x,"start",-1) < e),
                requires_resolution=context_unresolved and bool(re.search(r"\b(it|that|there|its)\b", raw, re.I))))
        start = b
    if not clauses: clauses = [ClauseCandidate("C1", 0, len(query), query)]
    relationships = tuple(ClauseRelationship(f"C{i+1}", f"C{i+2}",
                          "DEPENDS_ON" if re.search(r"\b(?:before|after) (?:it|that)\b", clauses[i+1].raw_text, re.I)
                          else rel, (a,b))
                          for i,(a,b,rel) in enumerate(cuts) if i+1 < len(clauses))
    # A multi-attribute comparison is one comparison group with multiple
    # information needs. Keep the original clause so targets stay together.
    comparison_facets = bool(
        _COMPARISON_GUARD.search(query)
        and re.search(r"\bin terms of\s+[^?]+?\band\s+[^?]+", query, re.I)
    )
    # Classify structural group using conservative evidence.
    if re.search(r"\b(or|either)\b", query, re.I):
        structure = "ALTERNATIVE"
    elif re.search(r"\b(if|unless|only if|whichever|provided that)\b|अगर|જો", query, re.I):
        structure = "CONDITIONAL"
    elif len(clauses) == 1:
        structure = "MULTI_FACET" if comparison_facets else "SINGLE"
        if re.search(r"\b(advantages and disadvantages|pros and cons|with .* and|\w+ and \w+ in Gujarati)\b", query, re.I): structure = "MULTI_FACET"
        if re.search(r"\b(or|either)\b", query, re.I): structure = "ALTERNATIVE"
    elif any(r.relationship == "CONDITION" for r in relationships): structure = "CONDITIONAL"
    elif any(r.relationship == "ALTERNATIVE" for r in relationships): structure = "ALTERNATIVE"
    elif any(r.relationship == "SEQUENCE" for r in relationships) or re.search(r"\b(first|before|then|after that|using that|using it|one day before it|in that slot|identify its|tell me how to get there|calculate how|draft a .* inquiry)\b|फिर|પછી", query, re.I): structure = "SEQUENTIAL"
    elif len({r.relationship for r in relationships}) > 1: structure = "MIXED_RELATIONSHIPS"
    else: structure = "PARALLEL"
    constraints = []
    global_ids = []
    introductory_scope = re.match(r"^\s*For\s+[^,]+,", query, re.I)
    for i, span in enumerate(_get(processed_query, "protected_spans", ()) or ()):
        cid = f"N2:SPAN:{i}"
        shared = bool(introductory_scope and len(clauses) > 1 and span.end <= introductory_scope.end()
                      and re.search(r"20\d{2}[-–/]\d{2,4}", span.text))
        targets = tuple(clause.clause_id for clause in clauses) if shared else ()
        constraints.append(ConstraintReference(
            cid, span.start, span.end, span.text, span.kind,
            "shared" if shared else "unresolved", "node2", targets,
        ))
        if shared:
            global_ids.append(cid)
    for i, c in enumerate(_get(processed_query, "constraints", ()) or ()):
        constraints.append(ConstraintReference(f"N2:ACTION:{i}", c.start, c.end, c.evidence, "action", "local", "node2"))
    seen_constraint_spans = {(item.start, item.end) for item in constraints}
    lexical_constraint_pattern = re.compile(
        r"\b(?:today|tomorrow|Monday|Tuesday|Gujarati|Hindi|English|between\s+\d+\s+and\s+\d+\s*(?:AM|PM)|(?:greater|less|fewer) than\s+\d+(?:\.\d+)?)\b|\d+(?:\.\d+)?%",
        re.I,
    )
    for i, match in enumerate(lexical_constraint_pattern.finditer(query)):
        if match.span() not in seen_constraint_spans:
            constraints.append(ConstraintReference(f"N5:LEX:{i}", *match.span(), match.group(0),
                "lexical_constraint", "shared" if len(clauses) == 1 else "unresolved", "node5"))
    for i, action in enumerate(_get(precheck_result, "prohibited_actions", ()) or ()):
        prohibited = _get(action, "action", "")
        if prohibited: constraints.append(ConstraintReference(f"N4:PROHIBIT:{i}", _get(action,"start",0), _get(action,"end",0), _get(action,"evidence",prohibited), "prohibition", "local", "node4"))
    prohibited_actions = tuple(dict.fromkeys(_get(x,"action","") for x in (_get(precheck_result,"prohibited_actions",()) or ()) if _get(x,"action","")))
    ambiguous = (bool(_get(processed_query, "ambiguity_flags", ())) or
                 bool(_get(precheck_result,"requires_semantic_resolution",False)) or
                 (context_unresolved and bool(re.search(r"\b(it|that|there|its)\b", query, re.I))))
    # Unresolved routing does not make the *structure* of an otherwise single
    # clause unknown. Reserve None for genuinely ambiguous compound boundaries.
    structurally_uncertain = bool(_get(processed_query, "ambiguity_flags", ()))
    result = CompoundAnalysis(structure, (len(clauses) > 1 or comparison_facets) if not structurally_uncertain else None, query, tuple(clauses), relationships,
        global_constraint_ids=tuple(global_ids), constraints=tuple(constraints), prohibited_actions=prohibited_actions,
        requires_semantic_resolution=ambiguous or any(c.requires_resolution for c in clauses),
        requires_clarification=bool(_get(precheck_result,"requires_clarification",False)),
        reason_codes=("CONNECTOR_BOUNDARY" if boundaries else "NO_COMPOUND_BOUNDARY",),
        degraded=bool(_get(processed_query,"degraded",False) or _get(precheck_result,"degraded",False)))
    if not validate_analysis(result):
        return CompoundAnalysis("UNCERTAIN", None, query, requires_semantic_resolution=True,
                                degraded=True, reason_codes=("VALIDATION_FAILED",))
    return result


def analyze_compound_query(processed_query: Any, selected_context: Any = None, precheck_result: Any = None) -> CompoundAnalysis:
    """Fail closed on malformed upstream objects or unexpected detector errors."""
    try:
        return _analyze_compound_query(processed_query, selected_context, precheck_result)
    except Exception:
        query = str(_get(processed_query, "raw_query", "") or "")
        return CompoundAnalysis("UNCERTAIN", None, query, requires_semantic_resolution=True,
                                degraded=True, reason_codes=("ANALYSIS_FAILED",))


analyze = analyze_compound_query
