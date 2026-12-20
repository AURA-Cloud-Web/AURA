"""Stage 11.5: Materiality and Per-Requirement Risk Assessment."""
from __future__ import annotations

import re

from .schemas import (
    AmbiguityResolutionInput,
    AmbiguityType,
    CandidateSetAssessment,
    InventoryAmbiguityRecord,
    Materiality,
    ResolutionRisk,
    UnresolvedCondition,
)

_HIGH_RISK_QUERY_RE = re.compile(
    r"\b(?:eligib(?:le|ility)|graduat(?:e|ion)|degree\s+requirement|academic\s+probation|"
    r"terminat(?:e|ion)|dismissal|disciplinary|anti[- ]ragging|plagiarism|attendance\s+shortage|"
    r"fail(?:ure|ing)?|backlog|re[- ]?exam|supplementary\s+exam|fee\s+refund|scholarship\s+cancel|"
    r"credit\s+requirement|minimum\s+cpi|minimum\s+cgpa|passing\s+criteria|medical\s+leave)\b",
    re.IGNORECASE,
)

_NON_MATERIAL_COURSE_ATTRS = frozenset({
    "credits",
    "credit",
    "prerequisites",
    "prerequisite",
    "course_code",
    "description",
    "overview",
})

_OFFERING_SENSITIVE_ATTRS = frozenset({
    "grading",
    "grading_policy",
    "evaluation",
    "syllabus",
    "instructor",
    "faculty",
    "professor",
    "office_hours",
    "schedule",
    "timetable",
    "room",
    "slot",
    "exam_weightage",
})

_INSTITUTION_WIDE_POLICY_RE = re.compile(
    r"\b(?:library\s+hours?|campus\s+area|anti[- ]ragging|hostel\s+curfew|medical\s+centre|"
    r"wifi|sports\s+complex|holiday\s+list|academic\s+calendar)\b",
    re.IGNORECASE,
)


def assess_materiality(
    ambiguity: InventoryAmbiguityRecord,
    assessment: CandidateSetAssessment,
    inp: AmbiguityResolutionInput,
) -> Materiality:
    """Stage 11.5a: Determine whether the ambiguity materially changes the answer."""
    q = inp.original_query or ""
    attrs = {a.lower() for a in ambiguity.requested_attributes}

    # Deferred retrieval dependencies or unknown entities are not intent ambiguity
    if ambiguity.condition == UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY:
        return Materiality.NON_MATERIAL

    # Course offering ambiguity when asking only for course-level invariant attributes (e.g., credits/prerequisites)
    if ambiguity.ambiguity_type == AmbiguityType.COURSE_OFFERING:
        if attrs and attrs.issubset(_NON_MATERIAL_COURSE_ATTRS):
            return Materiality.NON_MATERIAL
        if attrs and (attrs & _OFFERING_SENSITIVE_ATTRS):
            return Materiality.MATERIAL
        if re.search(r"\b(?:credits?|prerequisites?|course\s+description|what\s+is\s+[A-Z]{2,3}\d{3})\b", q, re.I) and not re.search(
            r"\b(?:grading|evaluation|syllabus|who\s+teaches|instructor|professor|schedule|slot|exam)\b", q, re.I
        ):
            return Materiality.NON_MATERIAL
        return Materiality.MATERIAL

    # Programme / batch ambiguity on institution-wide rules/facilities
    if ambiguity.ambiguity_type in (
        AmbiguityType.PROGRAMME,
        AmbiguityType.ADMISSION_BATCH,
        AmbiguityType.SPECIALIZATION,
    ):
        if _INSTITUTION_WIDE_POLICY_RE.search(q):
            return Materiality.NON_MATERIAL
        return Materiality.MATERIAL

    # Identity, referential, policy version, temporal, conflicting context are material
    if ambiguity.ambiguity_type in (
        AmbiguityType.FACULTY_IDENTITY,
        AmbiguityType.COURSE_IDENTITY,
        AmbiguityType.REFERENTIAL,
        AmbiguityType.POLICY_VERSION,
        AmbiguityType.POLICY_APPLICABILITY,
        AmbiguityType.CONFLICTING_CONTEXT,
        AmbiguityType.MISSING_REQUIRED_FIELD,
        AmbiguityType.RESULT_SET,
        AmbiguityType.COMPARISON_TARGET,
    ):
        return Materiality.MATERIAL

    return Materiality.UNKNOWN


def assess_risk(
    ambiguity: InventoryAmbiguityRecord,
    materiality: Materiality,
    inp: AmbiguityResolutionInput,
) -> ResolutionRisk:
    """Stage 11.5b: Per-requirement risk assessment with hard safety rules."""
    q = inp.original_query or ""

    # 1. Security / privacy / unauthorized / prohibited action -> SECURITY_SENSITIVE
    if (
        inp.privacy_status not in ("clear", "")
        or bool(inp.prohibited_actions)
        or any(
            rc in {"PRIVACY_POLICY_BLOCK", "UNSAFE_QUERY", "UNAUTHORIZED"}
            for rc in inp.precheck_reason_codes
        )
    ):
        return ResolutionRisk.SECURITY_SENSITIVE

    # 2. Action-sensitive (calendar writes, confirmations, mutations, bookings) -> ACTION_SENSITIVE
    if inp.has_action_intent or inp.has_pending_calendar_task or (
        inp.is_calendar_domain
        and re.search(
            r"\b(?:sync|unsync|delete|remove|cancel|move|reschedule|book|add|update|edit|confirm)\b",
            q,
            re.IGNORECASE,
        )
    ):
        return ResolutionRisk.ACTION_SENSITIVE

    # 3. High-stakes academic rules (eligibility, graduation, probation, disciplinary, grading, policy version) -> HIGH
    if (
        ambiguity.ambiguity_type in (
            AmbiguityType.POLICY_VERSION,
            AmbiguityType.POLICY_APPLICABILITY,
            AmbiguityType.CONFLICTING_CONTEXT,
        )
        or _HIGH_RISK_QUERY_RE.search(q)
    ):
        return ResolutionRisk.HIGH

    # 4. Non-material ambiguities are LOW risk
    if materiality == Materiality.NON_MATERIAL:
        return ResolutionRisk.LOW

    # 5. Entity/reference/offering ambiguities on informational queries -> MODERATE
    if ambiguity.ambiguity_type in (
        AmbiguityType.FACULTY_IDENTITY,
        AmbiguityType.COURSE_IDENTITY,
        AmbiguityType.COURSE_OFFERING,
        AmbiguityType.REFERENTIAL,
        AmbiguityType.PROGRAMME,
        AmbiguityType.SPECIALIZATION,
        AmbiguityType.ACADEMIC_YEAR,
        AmbiguityType.ADMISSION_BATCH,
        AmbiguityType.SEMESTER,
        AmbiguityType.TEMPORAL,
        AmbiguityType.RESULT_SET,
        AmbiguityType.COMPARISON_TARGET,
        AmbiguityType.MISSING_REQUIRED_FIELD,
    ):
        return ResolutionRisk.MODERATE

    return ResolutionRisk.LOW
