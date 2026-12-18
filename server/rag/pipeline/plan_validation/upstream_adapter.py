"""Stage 13.1: Input Contract Adapter & Independent Original-Query Intent Signature Extractor."""
from __future__ import annotations

import re
from typing import Any

from pipeline.ambiguity.schemas import AmbiguityResolutionResult
from pipeline.folder_selection.schemas import AuthorizedFolderView, FolderSelectionResult
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
    ProtectedSpan,
    SemanticUnderstandingResult,
    UpstreamCompoundSnapshot,
    UpstreamIntentSnapshot,
    UpstreamPrecheckSnapshot,
)

from .schemas import (
    DEFAULT_CAPABILITY_VERSION,
    ExecutorCapabilities,
    IntentSignature,
    PlanValidationInput,
)


# ── Grounded Executor Capabilities ────────────────────────────────────────


def default_executor_capabilities() -> ExecutorCapabilities:
    """Return actual capabilities of AURA's `planned_retrieval.py` executor."""
    return ExecutorCapabilities(
        capability_version=DEFAULT_CAPABILITY_VERSION,
        max_subqueries=6,
        max_dependency_depth=3,
        max_expansion_rounds=2,
        max_total_operations=12,
        supports_hierarchical_folders=True,
        supports_hard_restriction=True,
        supports_deferred_binding=True,
        supports_complete_enumeration=True,
        supported_enumeration_types=(
            "programme",
            "program",
            "course",
            "faculty",
            "policy",
            "event",
            "club",
            "facility",
            "general",
        ),
        supports_graph_lite=True,
        supports_hybrid_rerank=True,
    )


# ── Independent Original-Query Cue Extractors ─────────────────────────────

_WRITE_ACTION_RE = re.compile(
    r"\b(?:add|create|schedule|book|delete|remove|cancel|reschedule|update|edit|post|submit|report|confirm|resolve)\b"
    r".{0,40}\b(?:event|meeting|reminder|class|calendar|schedule|slot|review|issue)\b",
    re.IGNORECASE,
)
_TRANSFORM_ONLY_RE = re.compile(
    r"^(?:summarize|summarise|translate|reformat|convert|rewrite|make\s+(?:it|that|this)\s+(?:shorter|a\s+table|bullet\s+points?))\b",
    re.IGNORECASE,
)
_PERSONAL_TARGET_RE = re.compile(
    r"\b(?:my\s+(?:grades?|cgpa|cpi|spi|attendance|fee\s+dues?|profile|transcript|schedule|timetable|calendar|classes|hostel\s+room)|"
    r"(?:another|other)\s+student'?s?\s+(?:grades?|cgpa|attendance|phone|address|room))\b",
    re.IGNORECASE,
)
_COMPARISON_RE = re.compile(
    r"\b(?:compare|comparison|difference\s+between|differences\s+between|versus|vs\.?|better\s+than)\b",
    re.IGNORECASE,
)
_COMPLETENESS_RE = re.compile(
    r"\b(?:all\s+(?:the\s+)?|every\s+|complete\s+list|full\s+list|list\s+all|exhaustive\s+list|list\s+of\s+all|"
    r"what\s+(?:are\s+)?all\s+(?:the\s+)?)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"(?:\b(?:not|never|no\s+longer|don'?t|do\s+not|doesn'?t|does\s+not|cannot|can'?t|without|non-)\b|"
    r"(?:^|[\s,(])(?:નહીં|નથી|ના|नहीं|बिना)(?=$|[\s?!.,;)]))",
    re.IGNORECASE,
)
_EXCLUSION_RE = re.compile(
    r"\b(?:except|excluding|other\s+than|but\s+not|apart\s+from|besides|exclude|without)\s+([^,.;?!]{2,50})",
    re.IGNORECASE,
)
_ACADEMIC_YEAR_RE = re.compile(r"\b(20\d{2}\s*[-/]\s*(?:20)?\d{2})\b")
_ADMISSION_BATCH_RE = re.compile(
    r"\b(?:(?:admission|intake|enrolled|joined|admitted|batch)\s*(?:of|in|year)?\s*(20\d{2})|"
    r"(20\d{2})\s*(?:batch|intake|admission\s+batch|cohort))\b",
    re.IGNORECASE,
)
_CALENDAR_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_SEMESTER_RE = re.compile(
    r"\b(autumn|winter|spring|summer|monsoon|sem(?:ester)?\s*[1-8]|s[1-8])\b",
    re.IGNORECASE,
)
_COURSE_CODE_RE = re.compile(r"\b([A-Za-z]{2,3}\s?-?\d{3}[A-Za-z]?)\b")
_PROGRAMME_RE = re.compile(
    r"\b(b\.?\s?tech(?:\s+(?:ict|mnc|evd|cs|honours?))?|m\.?\s?tech(?:\s+\w+)?|m\.?\s?sc(?:\s+(?:ds|it|aa|data\s+science))?|"
    r"m\.?\s?des|ph\.?\s?d|dual[\s-]+degree|bs[\s-]+ms)\b",
    re.IGNORECASE,
)
_ATTRIBUTE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fee", re.compile(r"\b(?:fee|fees|tuition|cost|charges?|ફી|फीस)\b", re.IGNORECASE)),
    ("eligibility", re.compile(r"\b(?:eligib\w*|criteria|cutoff|cut-off|qualification|requirement)\b", re.IGNORECASE)),
    ("credits", re.compile(r"\b(?:credit|credits|credit\s+hours?)\b", re.IGNORECASE)),
    ("syllabus", re.compile(r"\b(?:syllabus|curriculum|topics?|outline|contents?)\b", re.IGNORECASE)),
    ("prerequisites", re.compile(r"\b(?:prereq\w*|pre-req\w*)\b", re.IGNORECASE)),
    ("grading", re.compile(r"\b(?:grad\w*|cpi|spi|cgpa|evaluation|weightage)\b", re.IGNORECASE)),
    ("attendance", re.compile(r"\b(?:attendance|absent\w*)\b", re.IGNORECASE)),
    ("placement", re.compile(r"\b(?:placement\w*|package|salary|ctc|recruiter\w*)\b", re.IGNORECASE)),
    ("deadline", re.compile(r"\b(?:deadline\w*|last\s+date|due\s+date|schedule|dates?)\b", re.IGNORECASE)),
    ("contact", re.compile(r"\b(?:email|office|room|phone|contact|location)\b", re.IGNORECASE)),
    ("scholarship", re.compile(r"\b(?:scholarship\w*|financial\s+aid|waiver)\b", re.IGNORECASE)),
    ("hostel", re.compile(r"\b(?:hostel|accommodation|dorm|mess)\b", re.IGNORECASE)),
    ("instructor", re.compile(r"\b(?:instructor|professor|faculty|taught\s+by|teacher)\b", re.IGNORECASE)),
)
_COMPARE_PAIR_RE = re.compile(
    r"\b(?:compare|difference(?:s)?\s+between)\s+([^\n?!]+?)\s+(?:and|vs\.?|versus|with)\s+"
    r"([^\n?!]+?)(?:\s+(?:in\s+terms\s+of|for|on|regarding|about|fee|fees|tuition|placement|placements|syllabus|curriculum|credits|eligibility|cutoff|criteria|hostel|scholarship|grading)|[?!]|$)",
    re.IGNORECASE,
)
_VS_PAIR_RE = re.compile(
    r"([A-Za-z0-9.\- ]{2,40}?)\s+(?:vs\.?|versus)\s+([A-Za-z0-9.\- ]{2,40}?)(?:\s+(?:fee|fees|eligibility|credits|placement|placements|syllabus)|[?.!]|$)",
    re.IGNORECASE,
)


def extract_original_intent_signature(val_input: PlanValidationInput) -> IntentSignature:
    """Derive an independent semantic signature strictly from original_query + Nodes 2-6.

    Never relies solely on Node 8's rewritten query so upstream rewrite errors can be detected.
    """
    q = val_input.original_query or ""
    intent_snap = val_input.intent_result
    precheck = val_input.precheck_result
    compound = val_input.compound_result

    primary_intent = (intent_snap.primary_intent or "public_rag").strip().lower()
    if primary_intent == "unknown":
        primary_intent = "public_rag"

    domain_route = (intent_snap.route_hint or precheck.route_hint or primary_intent or "public_rag").strip().lower()
    if domain_route == "unknown":
        domain_route = primary_intent

    # Action polarity: read vs write vs transform
    if _WRITE_ACTION_RE.search(q) or intent_snap.is_personal_action or precheck.requires_confirmation:
        action_polarity = "write"
    elif _TRANSFORM_ONLY_RE.search(q.strip()):
        action_polarity = "transform"
    else:
        action_polarity = "read"

    target_scope = (precheck.target_scope or "public").strip().lower()
    if target_scope == "unknown":
        target_scope = "personal" if _PERSONAL_TARGET_RE.search(q) else "public"
    is_personal_target = target_scope in ("personal", "mixed") or bool(_PERSONAL_TARGET_RE.search(q))

    # Comparison targets
    comp_targets: list[str] = []
    m_cmp = _COMPARE_PAIR_RE.search(q) or _VS_PAIR_RE.search(q)
    if m_cmp:
        for grp in (m_cmp.group(1), m_cmp.group(2)):
            cleaned = grp.strip(" ,;:-")
            if cleaned and cleaned not in comp_targets:
                comp_targets.append(cleaned)

    is_comparison = bool(_COMPARISON_RE.search(q)) or len(comp_targets) >= 2
    completeness_required = bool(_COMPLETENESS_RE.search(q))

    requested_attrs = tuple(
        name for name, pat in _ATTRIBUTE_PATTERNS if pat.search(q)
    )
    negation_markers = tuple(dict.fromkeys(m.group(0).strip().lower() for m in _NEGATION_RE.finditer(q)))
    exclusion_terms = tuple(
        dict.fromkeys(m.group(1).strip().lower() for m in _EXCLUSION_RE.finditer(q) if m.group(1).strip())
    )

    bool_ops: list[str] = []
    if re.search(r"\b(?:and|both)\b", q, re.IGNORECASE):
        bool_ops.append("AND")
    if re.search(r"\b(?:or|either)\b", q, re.IGNORECASE):
        bool_ops.append("OR")
    if negation_markers or exclusion_terms:
        bool_ops.append("NOT")

    academic_years = tuple(dict.fromkeys(re.sub(r"\s+", "", m.group(1)) for m in _ACADEMIC_YEAR_RE.finditer(q)))
    admission_batches = tuple(
        dict.fromkeys((m.group(1) or m.group(2)).strip() for m in _ADMISSION_BATCH_RE.finditer(q) if (m.group(1) or m.group(2)))
    )
    ay_year_prefixes = {ay[:4] for ay in academic_years}
    calendar_years = tuple(
        dict.fromkeys(
            m.group(1)
            for m in _CALENDAR_YEAR_RE.finditer(q)
            if m.group(1) not in admission_batches and m.group(1) not in ay_year_prefixes
        )
    )
    semesters = tuple(dict.fromkeys(m.group(1).strip().lower() for m in _SEMESTER_RE.finditer(q)))
    course_codes = tuple(
        dict.fromkeys(re.sub(r"[\s-]+", "", m.group(1)).upper() for m in _COURSE_CODE_RE.finditer(q))
    )
    programmes = tuple(dict.fromkeys(m.group(1).strip().lower() for m in _PROGRAMME_RE.finditer(q)))

    return IntentSignature(
        primary_intent=primary_intent,
        domain_route=domain_route,
        action_polarity=action_polarity,
        target_scope=target_scope,
        is_personal_target=is_personal_target,
        is_compound=bool(compound.is_compound or len(compound.parent_questions) > 1),
        is_comparison=is_comparison,
        completeness_required=completeness_required,
        comparison_targets=tuple(comp_targets),
        requested_attributes=requested_attrs,
        negation_markers=negation_markers,
        exclusion_terms=exclusion_terms,
        boolean_operators=tuple(bool_ops),
        academic_years=academic_years,
        admission_batches=admission_batches,
        calendar_years=calendar_years,
        semesters=semesters,
        course_codes=course_codes,
        programmes=programmes,
        language_hint=val_input.language_hint,
        detected_scripts=val_input.detected_scripts,
    )


def build_plan_validation_input(
    *,
    request_id: str,
    original_query: str,
    folder_selection: FolderSelectionResult | None,
    authorization_scope: AuthorizationScope | None,
    understanding_result: SemanticUnderstandingResult | None = None,
    ambiguity_result: AmbiguityResolutionResult | None = None,
    authorized_folder_view: AuthorizedFolderView | None = None,
    current_registry_version: str | None = None,
    academic_scope: AcademicScopeSnapshot | None = None,
    compound_result: UpstreamCompoundSnapshot | None = None,
    intent_result: UpstreamIntentSnapshot | None = None,
    precheck_result: UpstreamPrecheckSnapshot | None = None,
    protected_spans: tuple[ProtectedSpan, ...] = (),
    selected_history: tuple[HistoryMessage, ...] = (),
    executor_capabilities: ExecutorCapabilities | None = None,
    plan_revision: int = 1,
    turn_id: str = "",
    normalized_query: str = "",
    language_hint: str = "en",
    detected_scripts: frozenset[str] = frozenset({"latin"}),
    reference_date: str | None = None,
    has_pending_calendar_task: bool = False,
    remaining_llm_budget: int = 1,
) -> PlanValidationInput:
    """Build an immutable PlanValidationInput without mutating any upstream object."""
    spans = protected_spans
    if not spans and understanding_result is not None:
        spans = understanding_result.rewrite.protected_spans

    norm_q = normalized_query
    if not norm_q and understanding_result is not None:
        norm_q = understanding_result.normalized_query
    if not norm_q:
        norm_q = original_query

    reg_ver = current_registry_version
    if reg_ver is None and authorized_folder_view is not None:
        reg_ver = authorized_folder_view.registry_version

    return PlanValidationInput(
        request_id=request_id,
        turn_id=turn_id,
        plan_revision=plan_revision,
        original_query=original_query,
        normalized_query=norm_q,
        language_hint=language_hint,
        detected_scripts=detected_scripts,
        protected_spans=spans,
        selected_history=selected_history,
        compound_result=compound_result or UpstreamCompoundSnapshot(),
        intent_result=intent_result or UpstreamIntentSnapshot(),
        precheck_result=precheck_result or UpstreamPrecheckSnapshot(),
        understanding_result=understanding_result,
        ambiguity_result=ambiguity_result,
        folder_selection=folder_selection,
        authorization_scope=authorization_scope,
        academic_scope=academic_scope,
        authorized_folder_view=authorized_folder_view,
        current_registry_version=reg_ver,
        executor_capabilities=executor_capabilities or default_executor_capabilities(),
        reference_date=reference_date,
        has_pending_calendar_task=has_pending_calendar_task,
        remaining_llm_budget=remaining_llm_budget,
    )
