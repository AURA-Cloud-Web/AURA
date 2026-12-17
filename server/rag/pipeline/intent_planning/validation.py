"""Evidence and plan invariants. Lexical preservation is a necessary check only."""

import re
from graphlib import TopologicalSorter

from pipeline.compound_detection import validate_analysis
from pipeline.memory.context_selection import ContextStatus
from pipeline.prechecks.result_validator import validate_result
from pipeline.prechecks.schemas import PrivacyStatus, RouteHint, TargetScope
from pipeline.retrieval.folder_planner import validate_plan
from pipeline.understanding import FollowUpType, UnderstandingStatus
from pipeline.understanding.schema_validator import validate_preservation

from .classification import INFO, PRIVATE, WRITE, entities, permitted
from .schemas import Domain, Intent, Scope

ROUTES = {
    Intent.PUBLIC: "public_rag",
    Intent.PERSONAL: "personal_data",
    Intent.TIMETABLE: "timetable_read",
    Intent.REWORK: "generate",
    Intent.GREETING: "greeting_check",
    Intent.PULSE: "pulse_read",
    Intent.HYBRID: "pulse_read",
    Intent.CONTRIBUTE: "pulse_contribute",
}
PROTECTED = {Intent.TIMETABLE, Intent.PERSONAL, Intent.CONTRIBUTE, Intent.HYBRID, Intent.PULSE}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def verified_policy(policy):
    return (
        isinstance(policy.target_scope, TargetScope)
        and isinstance(policy.route_hint, RouteHint)
        and policy.privacy_status is PrivacyStatus.CLEAR
    )


def validate_inputs(u, processed, context, policy, compound):
    validate_result(policy)
    check(verified_policy(policy), "unverified_scope")
    check(
        u.raw_query == processed.raw_query == compound.original_query and u.raw_query.strip(),
        "query_mismatch",
    )
    verified_reply = policy.pending_task_ref is not None and u.questions == (u.raw_query,)
    check(
        (
            verified_reply
            or (
                context.status in (ContextStatus.OK, ContextStatus.PARTIAL)
                and not context.degraded
                and not context.unresolved_references
            )
        )
        and not processed.degraded
        and not compound.degraded
        and not u.degraded
        and not policy.degraded,
        "upstream_degraded",
    )
    check(
        u.status in (UnderstandingStatus.RESOLVED, UnderstandingStatus.PARTIAL)
        and isinstance(u.followup_type, FollowUpType)
        and u.question_records
        and validate_analysis(compound),
        "invalid_understanding",
    )
    check(
        set(compound.prohibited_actions) == {a.action for a in policy.prohibited_actions}
        and set(u.prohibited_actions) == set(compound.prohibited_actions),
        "prohibitions_changed",
    )
    clauses = {c.clause_id: c for c in compound.clauses}
    check(
        clauses and {c for q in u.question_records for c in q.source_clause_ids} == set(clauses),
        "missing_goal",
    )
    ids = {q.question_id for q in u.question_records}
    check(
        len(ids) == len(u.question_records) and all(isinstance(k, str) and k for k in ids),
        "duplicate_question",
    )
    evidence = {f"T{t.turn_index}": t.content for t in context.selected_turns}
    evidence.update({f"S{e.entry_index}": e.text for e in context.summary_entries if not e.superseded})
    for q in u.question_records:
        check(
            q.source_clause_ids and isinstance(q.followup_type, FollowUpType) and q.standalone_query.strip(),
            "invalid_question",
        )
        expected_constraints = {ref for k in q.source_clause_ids for ref in clauses[k].constraint_ids}
        check(
            expected_constraints
            <= set(q.inherited_constraint_ids)
            <= {ref.constraint_id for ref in compound.constraints},
            "changed_constraints",
        )
        original = " ".join(clauses[k].raw_text for k in q.source_clause_ids)
        check(
            original == q.original_text and all(r.source_id in evidence for r in q.evidence_refs),
            "invalid_source",
        )
        selected = " ".join(evidence[r.source_id] for r in q.evidence_refs)
        if "UNIFIED_PLAN_REUSED" in u.reason_codes:
            selected = " ".join(evidence.values())
        text = q.standalone_query
        validate_preservation(original, [{"text": text}], eligible_evidence=selected)
        for span in processed.protected_spans:
            if span.text in original:
                check(span.text.casefold() in text.casefold(), "lost_protected_span")
        # The same words in selected history cannot replace a present restriction.
        if re.search(r"\b(if|unless|not|never|don't|only if)\b", original + " " + text, re.IGNORECASE):
            check(original.casefold() == text.casefold(), "changed_restriction")
        if PRIVATE.search(original):
            check(PRIVATE.search(text), "lost_private_target")
        if any(WRITE.search(t) and not INFO.search(t) for t in (original, text)):
            check(WRITE.search(original) and text.strip() == original.strip(), "changed_action")
        for kind, value in entities(text, processed):
            if kind in {"resource_id", "time", "date", "course_code", "faculty_name", "academic_year"}:
                check(value.casefold() in (original + " " + selected).casefold(), "invented_entity")
    return clauses


def validate_draft(draft, u, role):
    if draft is None:
        return None
    clean = validate_plan(draft, query=u.raw_query)
    check(clean["safety"] == "safe", "unverified_safety")
    items = clean["sub_queries"]
    if clean["intent"] == Intent.HYBRID:
        check(all(item["query"].casefold() in u.raw_query.casefold() for item in items), "draft_mismatch")
    else:
        check(not items or tuple(item["query"] for item in items) == u.questions, "draft_mismatch")
    for item in items:
        check(all(permitted(f, role) for f in item["folders"]), "restricted_folder")
        for value in item["entities"].values():
            check(value.strip() and value.casefold() in item["query"].casefold(), "invented_entity")
    return clean


def dependencies(u, compound):
    owner = {}
    for q in u.question_records:
        for k in q.source_clause_ids:
            owner.setdefault(k, []).append(q.question_id)
    deps, alternatives, conditions = {}, {}, {}
    for q in u.question_records:
        refs = []
        for ref in q.depends_on:
            refs.extend(owner.get(ref, [ref]))
        deps[q.question_id] = refs
        conditions[q.question_id] = []
    for edge in compound.relationships:
        source, target = edge.source_id, edge.target_id
        check(
            edge.relationship
            in {"CONDITION", "DEPENDS_ON", "SEQUENCE", "ALTERNATIVE", "CONTRAST", "PARALLEL"},
            "unknown_relationship",
        )
        if edge.relationship == "ALTERNATIVE":
            check(source != target and target not in alternatives, "invalid_alternative")
            group = alternatives.setdefault(source, "alt:" + source)
            alternatives[target] = group
        for key in owner[target]:
            if edge.relationship in {"CONDITION", "DEPENDS_ON", "SEQUENCE"}:
                deps[key].extend(owner[source])
            if edge.relationship == "CONDITION":
                conditions[key].append(source)
    check(all(k in deps for refs in deps.values() for k in refs), "missing_dependency")
    order = tuple(TopologicalSorter(deps).static_order())
    return order, deps, conditions, alternatives


def validate_output(plan, policy, compound, role):
    check(
        plan.policy == policy
        and plan.relationships == compound.relationships
        and plan.constraints == compound.constraints
        and plan.global_constraint_refs == compound.global_constraint_ids,
        "policy_changed",
    )
    u = plan.understanding
    check(
        tuple(q.question_id for q in plan.questions) == tuple(q.question_id for q in u.question_records),
        "incomplete_plan",
    )
    _, deps, conditions, alternatives = dependencies(u, compound)
    for q, original in zip(plan.questions, u.question_records):
        check(
            q.standalone_query == original.standalone_query
            and q.source_clause_ids == original.source_clause_ids
            and set(q.depends_on) == set(deps[q.question_id])
            and set(conditions[q.question_id]) <= set(q.condition_refs)
            and q.alternative_group_id == alternatives.get(q.source_clause_ids[0])
            and set(original.inherited_constraint_ids) <= set(q.constraint_refs),
            "changed_relationship",
        )
        check(
            isinstance(q.scope_status, Scope)
            and isinstance(q.intent, Intent)
            and all(isinstance(d, Domain) for d in q.domains)
            and all(permitted(f, role) for f in q.folder_candidates)
            and all(v in q.standalone_query for _, v in q.entity_refs),
            "invalid_hints",
        )
        if q.scope_status != Scope.ACCEPTED or q.requires_clarification:
            check(q.route is None, "excluded_route")
            continue
        check(
            not q.requires_confirmation
            or (
                q.intent == Intent.CONTRIBUTE
                or policy.pending_task_ref
                or (
                    WRITE.search(original.original_text)
                    and not INFO.search(original.original_text)
                    and not q.condition_refs
                    and not q.alternative_group_id
                    and not q.depends_on
                    and not policy.prohibited_actions
                )
            ),
            "unsupported_confirmation",
        )
        check(
            q.intent in ROUTES
            and q.route
            == (
                "personal_tools"
                if q.requires_confirmation and q.intent != Intent.CONTRIBUTE
                else ROUTES[q.intent]
            ),
            "invalid_route",
        )
        check(
            q.requires_authorization or not (q.intent in PROTECTED or q.requires_confirmation),
            "authorization_lost",
        )
        if policy.pending_task_ref or (
            (policy.requires_confirmation or u.requires_confirmation) and len(plan.questions) == 1
        ):
            check(q.requires_confirmation, "confirmation_lost")
    return plan
