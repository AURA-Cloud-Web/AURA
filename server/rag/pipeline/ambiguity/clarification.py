"""Stage 11.7a: Template-First Multilingual Clarification Generation with Candidate Partitioning."""
from __future__ import annotations

from uuid import uuid4

from .schemas import (
    AmbiguityResolutionInput,
    AmbiguityType,
    CandidateCoverage,
    ClarificationOption,
    ClarificationRequest,
    RankedCandidate,
    ResolutionDecision,
    ResolutionRecord,
)


def _partition_candidates(
    candidates: tuple[RankedCandidate, ...],
    max_options: int,
) -> tuple[tuple[ClarificationOption, ...], bool]:
    """Partition > max_options candidates cleanly by entity_type / department / semester / initial letter."""
    if len(candidates) <= max_options:
        opts = tuple(
            ClarificationOption(
                option_id=f"opt_{i + 1}",
                index=i + 1,
                label=c.display_label or c.canonical_name,
                canonical_id=c.candidate_id,
                entity_type=c.entity_type,
                aliases=tuple(
                    str(x)
                    for x in (
                        c.metadata.get("course_code"),
                        c.metadata.get("instructor"),
                        *(c.metadata.get("course_names") or ()),
                    )
                    if isinstance(x, str) and x.strip()
                ),
                description=_candidate_desc(c),
                metadata=dict(c.metadata),
            )
            for i, c in enumerate(candidates)
        )
        return opts, False

    # Group by meaningful domain bucket (department, semester, academic_year, or entity_type)
    buckets: dict[str, list[RankedCandidate]] = {}
    for c in candidates:
        meta = c.metadata or {}
        bucket_key = (
            str(meta.get("department") or meta.get("programme") or meta.get("academic_year") or meta.get("semester") or "")
            .strip()
        )
        if not bucket_key:
            first_ch = (c.canonical_name[:1] or "#").upper()
            bucket_key = f"{c.entity_type.title()} ({first_ch})"
        buckets.setdefault(bucket_key, []).append(c)

    if 2 <= len(buckets) <= max_options:
        opts = tuple(
            ClarificationOption(
                option_id=f"opt_{i + 1}",
                index=i + 1,
                label=f"{bkey} ({len(items)} options)",
                entity_type=items[0].entity_type,
                description=", ".join(x.canonical_name for x in items[:3]) + ("..." if len(items) > 3 else ""),
                is_partition_group=True,
                metadata={"bucket": bkey, "candidate_ids": [x.candidate_id for x in items]},
            )
            for i, (bkey, items) in enumerate(sorted(buckets.items()))
        )
        return opts, True

    # Fallback: show top (max_options) options and mark partitioned so free-text is explicitly offered
    top_slice = candidates[:max_options]
    opts = tuple(
        ClarificationOption(
            option_id=f"opt_{i + 1}",
            index=i + 1,
            label=c.display_label or c.canonical_name,
            canonical_id=c.candidate_id,
            entity_type=c.entity_type,
            description=_candidate_desc(c),
            metadata=dict(c.metadata),
        )
        for i, c in enumerate(top_slice)
    )
    return opts, True


def _candidate_desc(c: RankedCandidate) -> str:
    meta = c.metadata or {}
    parts: list[str] = []
    for key in ("instructor", "semester", "academic_year", "programme", "department"):
        val = meta.get(key)
        if val:
            parts.append(str(val))
    return " · ".join(parts)


def _format_options_block(options: tuple[ClarificationOption, ...]) -> str:
    lines: list[str] = []
    for opt in options:
        if opt.description and opt.description not in opt.label:
            lines.append(f"{opt.index}. {opt.label} ({opt.description})")
        else:
            lines.append(f"{opt.index}. {opt.label}")
    return "\n".join(lines)


def _localized_question(
    rec: ResolutionRecord,
    options: tuple[ClarificationOption, ...],
    *,
    language: str,
    is_partitioned: bool,
    incomplete_set: bool,
) -> str:
    mention = rec.ambiguity.mention or "that"
    atype = rec.ambiguity.ambiguity_type
    opts_block = _format_options_block(options)

    if language == "gu":
        if options:
            header = f"'{mention}' માટે એકથી વધુ વિકલ્પો મળ્યા છે. કૃપા કરીને જણાવો તમે કોના વિશે પૂછી રહ્યા છો:"
            tail = "\nતમે નંબર, નામ લખી શકો છો અથવા અન્ય વિકલ્પ જણાવી શકો છો." if (incomplete_set or is_partitioned) else "\nકૃપા કરીને વિકલ્પ નંબર અથવા નામ જણાવો."
            return f"{header}\n{opts_block}{tail}"
        return f"કૃપા કરીને સ્પષ્ટ કરો કે '{mention}' થી તમારો અર્થ કયો વિષય, કોર્સ અથવા વ્યક્તિ છે?"

    if language == "hi":
        if options:
            header = f"'{mention}' के लिए एक से अधिक विकल्प मिले हैं। कृपया बताएं कि आप किसके बारे में पूछ रहे हैं:"
            tail = "\nआप नंबर, नाम लिख सकते हैं या कोई अन्य विकल्प बता सकते हैं।" if (incomplete_set or is_partitioned) else "\nकृपया विकल्प नंबर या नाम बताएं।"
            return f"{header}\n{opts_block}{tail}"
        return f"कृपया स्पष्ट करें कि '{mention}' से आपका आशय किस विषय, कोर्स या व्यक्ति से है?"

    if language == "hinglish":
        if options:
            header = f"'{mention}' ke liye multiple options mile hain. Aap kiske baare mein pooch rahe hain?"
            tail = "\nAap option number, exact name, ya koi aur option bhi bata sakte hain." if (incomplete_set or is_partitioned) else "\nPlease option number ya naam batayein."
            return f"{header}\n{opts_block}{tail}"
        return f"Please clarify karein ki '{mention}' se aapka matlab kaunsa course, faculty, ya topic hai?"

    if language == "gujlish":
        if options:
            header = f"'{mention}' maate ekthi vadhu options malya che. Tame kona vishe puchi rahya cho?"
            tail = "\nTame option number, naam, athva bijo option pan lakhi shako cho." if (incomplete_set or is_partitioned) else "\nPlease option number athva naam batavo."
            return f"{header}\n{opts_block}{tail}"
        return f"Please clear karo ke '{mention}' thi tamaro arth kayo course, faculty ke topic che?"

    # Default English templates by domain AmbiguityType
    if options:
        type_prompts = {
            AmbiguityType.FACULTY_IDENTITY: f"Multiple faculty members match '{mention}'. Which one are you asking about?",
            AmbiguityType.COURSE_IDENTITY: f"Multiple courses match '{mention}'. Which course do you mean?",
            AmbiguityType.COURSE_OFFERING: f"Multiple offerings exist for '{mention}'. Which offering do you mean?",
            AmbiguityType.PROGRAMME: f"Which programme does your question about '{mention}' apply to?",
            AmbiguityType.SPECIALIZATION: f"Which specialization do you mean for '{mention}'?",
            AmbiguityType.ACADEMIC_YEAR: f"Which academic year are you asking about for '{mention}'?",
            AmbiguityType.ADMISSION_BATCH: f"Which admission batch does this apply to?",
            AmbiguityType.POLICY_VERSION: f"Multiple policy versions may apply to '{mention}'. Which batch or effective year applies to you?",
            AmbiguityType.POLICY_APPLICABILITY: f"Which programme or batch should I check this policy for?",
            AmbiguityType.REFERENTIAL: f"What does '{mention}' refer to here?",
            AmbiguityType.CONFLICTING_CONTEXT: f"Your request has conflicting context around '{mention}'. Which one should I use?",
        }
        header = type_prompts.get(atype, f"Multiple options match '{mention}'. Which one do you mean?")
        tail = (
            "\nReply with the option number or name, or type another option if yours is not listed."
            if (incomplete_set or is_partitioned)
            else "\nReply with the option number or name (or say 'both' if you want all of them)."
        )
        return f"{header}\n{opts_block}{tail}"

    # No known options -> focused free-text question
    if atype == AmbiguityType.REFERENTIAL:
        return f"Could you specify what '{mention}' refers to (for example, the course, professor, or programme name)?"
    if atype == AmbiguityType.FACULTY_IDENTITY:
        return f"Could you share the full name or department of the faculty member '{mention}'?"
    if atype == AmbiguityType.COURSE_IDENTITY:
        return f"Could you share the exact course code or full course title for '{mention}'?"
    if atype in (AmbiguityType.POLICY_VERSION, AmbiguityType.POLICY_APPLICABILITY, AmbiguityType.ADMISSION_BATCH):
        return "Could you specify your programme and admission batch/academic year so I check the right policy?"
    if atype == AmbiguityType.CONFLICTING_CONTEXT:
        return "Your request contains conflicting constraints. Could you clarify which specific programme, year, or condition I should use?"
    return f"Could you clarify what you mean by '{mention}' so I can give you an accurate answer?"


def build_clarification_request(
    blocking_records: tuple[ResolutionRecord, ...],
    inp: AmbiguityResolutionInput,
    *,
    attempt_number: int = 1,
) -> ClarificationRequest | None:
    """Stage 11.7a: Build a single focused, template-first ClarificationRequest.

    When multiple blocking ambiguities exist, focuses on the highest-priority blocking
    ambiguity (preventing overwhelming multi-question walls).
    """
    if not blocking_records:
        return None

    # Prioritize highest risk, then first parent question
    risk_order = {
        "security_sensitive": 0,
        "action_sensitive": 1,
        "high": 2,
        "moderate": 3,
        "low": 4,
    }
    ordered = sorted(
        blocking_records,
        key=lambda r: (risk_order.get(r.risk.value, 5), r.ambiguity.parent_question_id, r.ambiguity_id),
    )
    primary = ordered[0]
    cands = primary.assessment.compatible_candidates
    incomplete_set = primary.assessment.coverage == CandidateCoverage.INCOMPLETE_CANDIDATE_SET

    options, is_partitioned = _partition_candidates(cands, inp.budget.max_clarification_options)
    question = _localized_question(
        primary,
        options,
        language=inp.language_hint,
        is_partitioned=is_partitioned,
        incomplete_set=incomplete_set,
    )

    reason_codes = tuple(
        dict.fromkeys(
            rc
            for rec in ordered
            for rc in rec.reason_codes
        )
    )

    return ClarificationRequest(
        clarification_id=f"clr_{uuid4().hex[:12]}",
        ambiguity_ids=tuple(r.ambiguity_id for r in ordered),
        parent_question_ids=tuple(dict.fromkeys(r.ambiguity.parent_question_id for r in ordered)),
        language=inp.language_hint,
        question=question,
        options=options,
        allow_free_text=True,
        allow_multiple_selection=len(options) >= 2 and primary.risk.value not in {"action_sensitive", "security_sensitive"},
        is_partitioned=is_partitioned,
        reason_codes=reason_codes,
        attempt_number=attempt_number,
        max_attempts=inp.budget.max_clarification_attempts,
    )
