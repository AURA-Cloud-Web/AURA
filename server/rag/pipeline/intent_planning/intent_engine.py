"""Turn validated Node 6 records into immutable, non-executable routing proposals."""

import re
from dataclasses import replace

from pipeline.compound_detection.schemas import CompoundAnalysis
from pipeline.prechecks.calendar_precheck import (
    is_public_calendar_document,
    validate_calendar_arguments,
)
from pipeline.prechecks.schemas import (
    PendingTaskStatus,
    PreCheckResult,
    PreCheckStatus,
    PrivacyStatus,
    RouteHint,
)
from pipeline.timetable.agent import _is_calendar_unsync_intent
from pipeline.understanding import FollowUpType, UnderstandingResult

from . import semantic
from .classification import (
    CONDITION,
    INFO,
    RULES,
    WRITE,
    classify_local,
    domains,
    entities,
    scope,
)
from .schemas import Domain, Intent, PlannedQuestion, Scope, Source, ValidatedIntentPlan
from .validation import (
    PROTECTED,
    ROUTES,
    check,
    dependencies,
    validate_draft,
    validate_inputs,
    validate_output,
)


def can_propose(*, explicit, prohibited, conditional, missing, alternative):
    return explicit and not prohibited and not conditional and not missing and not alternative


def _operation(
    q,
    tags,
    intent,
    verdict,
    clauses,
    processed,
    policy,
    compound,
    hints,
    dependencies,
    conditions,
    alternative,
    reviewing=False,
):
    text = q.standalone_query
    spans = [clauses[k] for k in q.source_clause_ids]
    actions = tuple(
        a for a in policy.action_candidates if any(a.start < c.end and a.end > c.start for c in spans)
    )
    prohibition = any(c.polarity == "prohibited" for c in spans) or any(
        a.start < c.end and a.end > c.start for a in policy.prohibited_actions for c in spans
    )
    constraints = tuple(
        dict.fromkeys(
            (
                *q.inherited_constraint_ids,
                *compound.global_constraint_ids,
                *(
                    x.constraint_id
                    for x in compound.constraints
                    if set(q.source_clause_ids).intersection(x.target_clause_ids)
                    or any(c.start <= x.start < c.end for c in spans)
                ),
            )
        )
    )
    refs = list(conditions)
    refs.extend(condition for a in actions for condition in a.conditions)
    # A stated interest is input to a recommendation, not an external
    # condition to evaluate before executing an action.
    from pipeline.retrieval.academic_guidance import attendance_request
    preference = (intent == Intent.PUBLIC and not actions and not WRITE.search(text)
                  and len(CONDITION.findall(q.original_text)) == 1
                  and (attendance_request(q.original_text) or re.search(r"\belectives?\b.*\bif i (?:want to|am interested in|plan to|like)\b",
                                q.original_text, re.I)))
    if not preference and CONDITION.search(q.original_text) and not re.match(r"\s*(?:check|see|find out)\s+if\b", q.original_text, re.IGNORECASE):
        refs.extend(q.source_clause_ids)
    pending = policy.pending_task_ref is not None
    write = (
        pending
        or (policy.requires_confirmation and bool(actions))
        or (bool(WRITE.search(text)) and not INFO.search(text) and intent != Intent.REWORK)
    )
    # An explicit study-plan opt-out is a read-only planning request.
    if (
        prohibition
        and re.search(r"\bstudy plan\b", text, re.IGNORECASE)
        and re.search(r"\b(?:don't|do not) add anything to (?:google )?calendar\b", text, re.IGNORECASE)
        and not actions
        and not pending
    ):
        write = prohibition = False
    if reviewing and intent == Intent.CONTRIBUTE:
        # Every word is the student's comment. Publishing it has its own draft and confirmation.
        write = prohibition = False
        refs = []
    reasons = []
    if write:
        missing, errors = validate_calendar_arguments(q.original_text, actions)
        explicit = (
            pending
            or _is_calendar_unsync_intent(text)
            or any(a.action not in {"show", "tell"} for a in actions)
        )
        if not can_propose(
            explicit=explicit,
            prohibited=prohibition,
            conditional=bool(refs),
            missing=bool(missing or errors),
            alternative=bool(alternative),
        ):
            reasons.extend((*missing, *errors, "unresolved_action"))
        if intent not in {Intent.PERSONAL, Intent.TIMETABLE}:
            reasons.append("unsupported_action")
        if len(compound.clauses) > 1 and policy.prohibited_actions:
            reasons.append("target_verification_required")
    if prohibition:
        reasons.append("prohibited_action")
    if q.unresolved_references or not q.standalone_resolved or intent == Intent.UNKNOWN:
        reasons.append("unresolved_question")
    if dependencies and write:
        reasons.append("awaiting_prerequisite")
    if verdict != Scope.ACCEPTED:
        reasons.append(verdict.value)
    if reasons and verdict == Scope.ACCEPTED:
        verdict = Scope.UNKNOWN
    route = None
    folders = ()
    if verdict == Scope.ACCEPTED:
        route = "personal_tools" if write else ROUTES[intent]
        if intent in {Intent.PUBLIC, Intent.HYBRID}:
            folders = (
                tuple(hints.get("folders", ()))
                or tuple(dict.fromkeys(RULES[d][1] for d in tags if RULES[d][1]))[:2]
            )
    values = tuple(dict.fromkeys((*entities(text, processed), *hints.get("entities", {}).items())))
    return PlannedQuestion(
        q.question_id,
        q.source_clause_ids,
        text,
        intent,
        tags,
        values,
        folders,
        route,
        verdict,
        tuple(dict.fromkeys(dependencies)),
        tuple(refs),
        constraints,
        alternative,
        intent in PROTECTED or write or policy.requires_authorization,
        write or intent == Intent.CONTRIBUTE,
        verdict == Scope.UNKNOWN,
        tuple(reasons),
    )


def build_plan(
    understanding,
    *,
    processed_query,
    selected_context,
    precheck_result,
    compound_analysis,
    draft=None,
    role="public",
    safety=None,
    excluded=(),
    complete=None,
    lane=None,
    reviewing=False,
):
    """Accept only server-built upstream records. User input never supplies policy fields."""
    u, p, c = understanding, precheck_result, compound_analysis
    calls = 0
    if (
        not isinstance(p, PreCheckResult)
        or not isinstance(c, CompoundAnalysis)
        or not isinstance(u, UnderstandingResult)
    ):
        raise TypeError("missing_upstream_contract")

    def stop(status, reason):
        return ValidatedIntentPlan(
            u,
            p,
            (),
            c.relationships,
            c.constraints,
            c.global_constraint_ids,
            Source.FALLBACK,
            calls,
            status,
            (reason,),
        )

    if p.status == PreCheckStatus.BLOCKED or p.privacy_status == PrivacyStatus.RESTRICTED:
        return stop("blocked", "privacy_or_safety")
    if u.terminal_status or c.terminal_status:
        return stop(u.terminal_status or c.terminal_status, "upstream_terminal")
    if safety in ("unsafe", "wellness") or (
        isinstance(draft, dict) and draft.get("safety") in ("unsafe", "wellness")
    ):
        return stop("blocked", "unsafe")
    argument_gap = p.status == PreCheckStatus.CLARIFICATION and p.reason_codes == (
        "CALENDAR_ARGUMENTS_INCOMPLETE",
    )
    if (
        (p.status != PreCheckStatus.OK or p.requires_clarification) and not (argument_gap or reviewing)
    ) or u.requires_clarification:
        return stop("clarification", "upstream_clarification")
    try:
        check(safety == "safe", "unverified_safety")
        check(
            (p.pending_task_status == PendingTaskStatus.VALID) == bool(p.pending_task_ref)
            and p.pending_task_status != PendingTaskStatus.INVALID,
            "invalid_pending",
        )
        if p.route_hint == RouteHint.PENDING_ACTION or u.followup_type == FollowUpType.CONFIRMATION:
            check(p.pending_task_ref and u.questions == (u.raw_query,), "unverified_confirmation")
        clauses = validate_inputs(u, processed_query, selected_context, p, c)
        order, deps, conditions, alternatives = dependencies(u, c)
        clean = validate_draft(draft, u, role)
        source = Source.UNIFIED if clean else Source.RULES
        items = clean["sub_queries"] if clean and clean["intent"] != Intent.HYBRID else []
        decisions, pending = {}, {}
        for i, q in enumerate(u.question_records):
            text = q.standalone_query
            verdicts = (scope(q.original_text, role), scope(text, role))
            if Scope.UNSAFE in verdicts:
                return stop("blocked", "unsafe")
            verdict = next((v for v in verdicts if v != Scope.ACCEPTED), Scope.ACCEPTED)
            if text in excluded and verdict == Scope.ACCEPTED:
                verdict = Scope.OFF_TOPIC
            tags = domains(text)
            intent = classify_local(q, tags, p.pending_task_ref)
            if clean:
                proposed = Intent(clean["intent"])
                if proposed in (Intent.CONTRIBUTE, Intent.PULSE, Intent.HYBRID):
                    # Words such as "lectures" don't make a review a question about a timetable.
                    in_review = reviewing and proposed == Intent.CONTRIBUTE
                    check(in_review or intent not in PROTECTED, "private_pulse")
                    intent = proposed
                elif intent == Intent.UNKNOWN or (
                    len(u.questions) == 1
                    and proposed in PROTECTED
                    and not (
                        intent == Intent.PUBLIC
                        and is_public_calendar_document(q.original_text)
                        and is_public_calendar_document(text)
                    )
                ):
                    intent = proposed
            elif lane and intent == Intent.UNKNOWN and len(u.questions) == 1:
                # Planning already chose a tool lane. Asking a model again
                # would add a call and can only lose that decision.
                intent = Intent(lane)
            if (
                len(u.questions) == 1
                and p.requires_authorization
                and intent in (Intent.PUBLIC, Intent.UNKNOWN)
            ):
                intent = Intent.PERSONAL
            if intent == Intent.UNKNOWN and verdict == Scope.ACCEPTED and q.standalone_resolved:
                pending[q.question_id] = {
                    "text": text,
                    "depends_on": deps[q.question_id],
                    "constraints": q.inherited_constraint_ids,
                    "prohibited": c.prohibited_actions,
                }
            decisions[q.question_id] = (q, tags, intent, verdict, items[i] if items else {})
        proposals, reasons = {}, ()
        if pending and semantic.enabled() and not argument_gap:
            proposals, source, calls, reasons = semantic.classify(
                pending, repaired=u.llm_calls > 1, complete=complete
            )
        planned = {}
        for key in order:
            q, tags, intent, verdict, hints = decisions[key]
            if key in proposals:
                proposal = proposals[key]
                intent, tags = proposal.intent, proposal.domains
                if intent == Intent.PUBLIC and (not tags or Domain.RECORDS in tags):
                    intent = Intent.UNKNOWN
            op = _operation(
                q,
                tags,
                intent,
                verdict,
                clauses,
                processed_query,
                p,
                c,
                hints,
                deps[key],
                conditions[key],
                alternatives.get(q.source_clause_ids[0]),
                reviewing,
            )
            if any(planned[k].route is None for k in deps[key]):
                op = replace(
                    op,
                    route=None,
                    scope_status=Scope.UNKNOWN,
                    requires_clarification=True,
                    reason_codes=(*op.reason_codes, "prerequisite_unavailable"),
                )
            planned[key] = op
        result = ValidatedIntentPlan(
            u,
            p,
            tuple(planned[k] for k in decisions),
            c.relationships,
            c.constraints,
            c.global_constraint_ids,
            source,
            calls,
            terminal_status="clarification" if argument_gap and not reviewing else None,
            reason_codes=reasons,
        )
        return validate_output(result, p, c, role)
    except (ValueError, KeyError, AttributeError, TypeError, IndexError) as exc:
        return stop("degraded", str(exc) if isinstance(exc, ValueError) else "invalid_upstream")
