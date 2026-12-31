"""Validate a freshly produced Node 7 plan and schedule its restricted routes."""

from dataclasses import replace
from graphlib import TopologicalSorter

from pipeline.compound_detection import validate_analysis
from pipeline.compound_detection.schemas import CompoundAnalysis
from pipeline.intent_planning import Intent, Scope, ValidatedIntentPlan
from pipeline.intent_planning.classification import CONDITION
from pipeline.intent_planning.validation import (
    PROTECTED,
    ROUTES,
    validate_output,
    verified_policy,
)
from pipeline.model_call_budget import calls_used, remaining_calls
from pipeline.prechecks.schemas import PendingTaskStatus, PreCheckStatus, PrivacyStatus

from .authorization import HandoffError, authorized, bind_task, require, route_available
from .schemas import (
    VERSION,
    Condition,
    ExecutionHandoff,
    OperationHandoff,
    OperationType,
    Prerequisite,
    RuntimeEvidence,
    Status,
)

_TASK_ROUTE = "personal_tools"
REGISTERED = frozenset((*ROUTES.values(), _TASK_ROUTE))
_CALENDAR_ACTIONS = frozenset(
    {
        "add",
        "create",
        "schedule",
        "book",
        "move",
        "shift",
        "reschedule",
        "change",
        "cancel",
        "delete",
        "remove",
        "sync",
        "unsync",
        "plan",
        "disconnect",
        "connect",
        "link",
    }
)


def route_eligible(route, expected, available):
    return route in REGISTERED and route == expected and available


def dependencies_ready(prerequisites):
    return all(p is Prerequisite.COMPLETED for p in prerequisites)


def condition_status(states):
    if Condition.INVALID in states:
        return Status.INVALID
    if Condition.NOT_SATISFIED in states:
        return Status.SKIPPED
    if Condition.UNKNOWN in states:
        return Status.CONDITION
    return None


def _ordered(questions):
    ids = tuple(q.question_id for q in questions)
    require(all(type(k) is str and k.strip() for k in ids) and len(set(ids)) == len(ids), "operation_ids")
    deps = {q.question_id: q.depends_on for q in questions}
    keys = set(deps)
    require(all(k not in refs and set(refs) <= keys for k, refs in deps.items()), "invalid_dependency")
    return tuple(TopologicalSorter(deps).static_order())


def _actions(original, policy, source_clauses):
    """The actions that these clauses ask for, and that the question still says in the same words."""
    def said(action, clause):
        # The evidence can start with the word that joins two parts ("and add ..."), the clause does not.
        inside = action.evidence[max(clause.start - action.start, 0):clause.end - action.start]
        return action.start < clause.end and action.end > clause.start and inside.strip().casefold() in original.casefold()

    return tuple(action for action in policy.action_candidates if any(said(action, clause) for clause in source_clauses))


def _status_for_operation(q, operation, *, dag, evidence, policy, scope, available):
    if q.scope_status in {Scope.RESTRICTED, Scope.UNSAFE}:
        return Status.DENIED, "question_restricted"
    if q.scope_status is Scope.OFF_TOPIC:
        return Status.SKIPPED, "question_out_of_scope"
    if operation.requires_authorization and not authorized(scope, policy.target_scope):
        return Status.AUTHORIZATION, "verified_identity_required"
    if operation.dependency_ids:
        blocked = {Status.DENIED, Status.INVALID, Status.SKIPPED, Status.AUTHORIZATION}
        if any(dag[k].status in blocked for k in operation.dependency_ids):
            return Status.DEPENDENCY, "prerequisite_unavailable"
        completions = tuple(evidence.get(k) for k in operation.dependency_ids)
        if not dependencies_ready(completions):
            return Status.DEPENDENCY, (
                "prerequisite_failed" if Prerequisite.FAILED in completions else "prerequisite_pending"
            )
    result = condition_status(operation.conditions)
    if result is not None:
        return result, "condition_" + {
            Status.INVALID: "invalid",
            Status.SKIPPED: "false",
            Status.CONDITION: "unknown",
        }[result]
    if operation.operation_type is OperationType.TASK_DECISION:
        return Status.READY, ""
    if not available:
        return Status.DENIED, "route_unavailable"
    if operation.operation_type is OperationType.PROPOSAL:
        if not scope.calendar_enabled and any(a.action in {"sync", "unsync"} for a in operation.arguments):
            return Status.DENIED, "calendar_unavailable"
        if any(code in q.reason_codes for code in ("prohibited_action", "target_verification_required")):
            return Status.DENIED, "prohibited_action"
        if not operation.arguments and q.intent is not Intent.CONTRIBUTE:
            return Status.CLARIFICATION, "action_arguments_unverified"
        if q.route is None or q.requires_clarification:
            return Status.CLARIFICATION, "missing_or_unresolved_arguments"
        return Status.CONFIRMATION, "confirmation_required"
    if q.route is None or q.requires_clarification:
        return Status.CLARIFICATION, "unresolved_route"
    return Status.READY, ""


def build_handoff(
    plan,
    *,
    plan_id,
    expected_scope,
    current_scope,
    identity,
    compound,
    policy,
    raw_query,
    card=None,
    evidence=None,
    clock=None,
    load_task=None,
    capability=None,
):
    """Build at the graph boundary. Runtime evidence is a trusted server input only."""
    start = calls_used()
    scope = current_scope
    restrictions = getattr(policy, "prohibited_actions", ())
    constraints = getattr(compound, "global_constraint_ids", ())

    def envelope(*, operations=(), order=(), terminal=None, reasons=()):
        return ExecutionHandoff(
            raw_query,
            plan_id,
            scope,
            operations,
            order,
            restrictions,
            constraints,
            terminal,
            reasons,
            remaining_calls(),
            calls_used() - start,
        )

    try:
        require(isinstance(plan, ValidatedIntentPlan) and plan.version == VERSION, "unsupported_plan")
        require(plan.raw_query == raw_query and plan.policy is policy, "upstream_binding")
        if policy.status is PreCheckStatus.BLOCKED or policy.privacy_status is PrivacyStatus.RESTRICTED:
            return envelope(terminal="blocked", reasons=("terminal_policy",))
        if plan.terminal_status and not (
            plan.terminal_status == "clarification"
            and policy.reason_codes == ("CALENDAR_ARGUMENTS_INCOMPLETE",)
            and plan.questions
        ):
            return envelope(terminal=plan.terminal_status, reasons=plan.reason_codes)
        require(scope == expected_scope, "stale_scope")
        require(isinstance(compound, CompoundAnalysis) and validate_analysis(compound), "invalid_compound")
        require(verified_policy(policy), "unverified_privacy_or_scope")
        require(
            not (policy.degraded or compound.degraded or plan.understanding.degraded), "degraded_evidence"
        )
        require(
            policy.version == plan.understanding.version == compound.version == VERSION,
            "unsupported_evidence",
        )
        order = _ordered(plan.questions)
        validate_output(plan, policy, compound, scope.effective_role)
        require(bool(plan.questions), "missing_operations")
        if evidence is not None:
            require(
                isinstance(evidence, RuntimeEvidence)
                and evidence.plan_id == plan_id
                and evidence.scope == scope,
                "stale_runtime_evidence",
            )
        prerequisites = dict(evidence.prerequisites) if evidence else {}
        conditions = dict(evidence.conditions) if evidence else {}
        selections = dict(evidence.alternatives) if evidence else {}
        require(
            all(isinstance(v, Prerequisite) and k in order for k, v in prerequisites.items()),
            "invalid_runtime_dependency",
        )
        capability = capability or route_available
        groups = {}
        for q in plan.questions:
            if q.alternative_group_id:
                groups.setdefault(q.alternative_group_id, set()).add(q.question_id)
        require(
            all(group in groups and member in groups[group] for group, member in selections.items()),
            "invalid_alternative_selection",
        )

        reference = policy.pending_task_ref
        require(card is None or reference is not None, "missing_verified_task")
        binding = None
        if reference:
            require(
                authorized(scope, policy.target_scope)
                and policy.pending_task_status is PendingTaskStatus.VALID
                and len(plan.questions) == 1
                and not restrictions
                and not plan.degraded,
                "unverified_task",
            )
            binding = bind_task(reference, scope, identity, raw_query, card, clock=clock, load_task=load_task)

        questions = {q.question_id: q for q in plan.questions}
        originals = {q.question_id: q for q in plan.understanding.question_records}
        clauses = {c.clause_id: c for c in compound.clauses}
        known_constraints = {c.constraint_id for c in compound.constraints}
        declared_conditions = {ref for q in plan.questions for ref in q.condition_refs}
        require(
            set(conditions) <= declared_conditions
            and all(isinstance(v, Condition) for v in conditions.values()),
            "invalid_condition_evidence",
        )
        schedule = {}
        for key in order:
            q, original = questions[key], originals[key]
            source_clauses = tuple(clauses[i] for i in q.source_clause_ids)
            args = _actions(original.original_text, policy, source_clauses)
            known_conditions = set(q.source_clause_ids) | set(clauses) | known_constraints
            known_conditions.update(condition for action in args for condition in action.conditions)
            require(
                set(q.condition_refs) <= known_conditions and set(q.constraint_refs) <= known_constraints,
                "unbound_restriction",
            )
            # "4/5, if you like maths" is a review's own wording, not a condition for an action.
            if (CONDITION.search(original.original_text) and q.requires_confirmation
                    and q.intent is not Intent.CONTRIBUTE):
                require(bool(q.condition_refs), "dropped_condition")
            if q.requires_confirmation and q.intent is not Intent.CONTRIBUTE:
                require(not plan.degraded, "degraded_write")
                if not binding:
                    require(q.standalone_query == original.original_text, "proposal_wording_changed")
                    args = tuple(a for a in args if a.action in _CALENDAR_ACTIONS)
            op_type = (
                OperationType.TASK_DECISION
                if binding
                else OperationType.PROPOSAL
                if q.requires_confirmation
                else OperationType.RESPONSE
                if q.intent in {Intent.GREETING, Intent.REWORK}
                else OperationType.READ
            )
            expected = (
                _TASK_ROUTE
                if binding or (q.requires_confirmation and q.intent is not Intent.CONTRIBUTE)
                else ROUTES.get(q.intent)
            )
            available = bool(q.route and route_eligible(q.route, expected, capability(q.route, identity)))
            alternative = q.alternative_group_id
            inline_choice = (
                alternative is None and compound.query_structure == "ALTERNATIVE" and q.requires_confirmation
            )
            if inline_choice:
                alternative = "inline:" + key
            condition_values = tuple(conditions.get(ref, Condition.UNKNOWN) for ref in q.condition_refs)
            operation = OperationHandoff(
                key,
                (original.question_id,),
                q.source_clause_ids,
                q.standalone_query,
                q.intent,
                q.domains,
                q.route,
                op_type,
                q.entity_refs,
                args,
                original.evidence_refs,
                q.folder_candidates,
                q.depends_on,
                q.condition_refs,
                condition_values,
                alternative,
                q.constraint_refs,
                q.requires_authorization,
                q.requires_confirmation,
                binding,
                Status.INVALID,
            )
            status, reason = _status_for_operation(
                q,
                operation,
                dag=schedule,
                evidence=prerequisites,
                policy=policy,
                scope=scope,
                available=q.route is None or available,
            )
            argument_preview = (
                policy.reason_codes == ("CALENDAR_ARGUMENTS_INCOMPLETE",)
                and len(questions) == 1
                and q.requires_confirmation
                and q.requires_authorization
                and args
                and not restrictions
                and not q.condition_refs
                and not q.depends_on
                and not alternative
                and not binding
                and status is Status.CLARIFICATION
                and capability(_TASK_ROUTE, identity)
            )
            if argument_preview:
                status, reason = Status.CONFIRMATION, "argument_clarification_only"
            if alternative and status not in {
                Status.DENIED,
                Status.SKIPPED,
                Status.AUTHORIZATION,
                Status.INVALID,
            }:
                if inline_choice or alternative not in selections:
                    status, reason = Status.ALTERNATIVE, "alternative_unselected"
                elif selections[alternative] != key:
                    status, reason = Status.SKIPPED, "alternative_not_selected"
            schedule[key] = replace(
                operation,
                status=status,
                reason_codes=tuple(dict.fromkeys((*q.reason_codes, reason))) if reason else q.reason_codes,
                route=(
                    _TASK_ROUTE
                    if argument_preview
                    else q.route
                    if status in {Status.READY, Status.CONFIRMATION} and available
                    else None
                ),
            )
        handoff = envelope(operations=tuple(schedule[k] for k in order), order=order)
        validate_handoff(handoff, plan, prerequisites=prerequisites)
        return handoff
    except HandoffError as exc:
        return envelope(terminal="invalid", reasons=(str(exc),))
    except Exception:  # noqa: BLE001 - registry and datastore failures must fail closed
        return envelope(terminal="invalid", reasons=("handoff_validation_failed",))


def validate_handoff(handoff, plan, *, prerequisites=None):
    """Recheck policy invariants and descriptor capabilities before dispatch."""
    require(
        handoff.llm_calls == 0
        and handoff.raw_query == plan.raw_query
        and handoff.global_constraint_refs == plan.global_constraint_refs
        and handoff.prohibited_actions == plan.prohibited_actions,
        "handoff_policy_mismatch",
    )
    questions = {q.question_id: q for q in plan.questions}
    prerequisites = prerequisites or {}
    require(
        tuple(op.operation_id for op in handoff.operations) == handoff.dependency_order
        and set(handoff.dependency_order) == questions.keys(),
        "incomplete_handoff",
    )
    seen = set()
    chosen = set()
    for op in handoff.operations:
        q = questions[op.operation_id]
        require(
            op.operation_id not in seen and isinstance(op.status, Status) and set(op.dependency_ids) <= seen,
            "handoff_schedule",
        )
        seen.add(op.operation_id)
        require(
            op.source_question_ids == (q.question_id,)
            and op.query == q.standalone_query
            and op.target_refs == q.entity_refs
            and op.source_clause_ids == q.source_clause_ids
            and op.dependency_ids == q.depends_on
            and op.condition_refs == q.condition_refs
            and op.constraint_refs == q.constraint_refs
            and op.intent == q.intent
            and op.domains == q.domains
            and op.folder_candidates == q.folder_candidates
            and op.requires_authorization == q.requires_authorization
            and op.requires_confirmation == q.requires_confirmation,
            "handoff_question_mismatch",
        )
        if op.route is None:
            require(op.status is not Status.READY, "missing_handoff_route")
            continue
        argument_preview = (
            op.operation_type is OperationType.PROPOSAL
            and op.status is Status.CONFIRMATION
            and op.route == _TASK_ROUTE
            and q.route is None
            and "argument_clarification_only" in op.reason_codes
        )
        require(
            op.route in REGISTERED
            and (op.route == q.route or argument_preview)
            and (op.intent not in PROTECTED or op.requires_authorization),
            "unauthorized_handoff_route",
        )
        require(
            op.status is Status.READY or (op.status is Status.CONFIRMATION and op.requires_confirmation),
            "premature_handoff",
        )
        require(
            (not op.requires_authorization or authorized(handoff.scope, plan.policy.target_scope))
            and len(op.conditions) == len(op.condition_refs)
            and all(isinstance(value, Condition) for value in op.conditions)
            and condition_status(op.conditions) is None
            and dependencies_ready(tuple(prerequisites.get(key) for key in op.dependency_ids)),
            "handoff_prerequisites",
        )
        require(
            all(a in plan.policy.action_candidates and a.polarity == "affirmed" for a in op.arguments),
            "handoff_arguments",
        )
        if op.requires_confirmation and op.status is Status.READY:
            require(
                op.operation_type is OperationType.TASK_DECISION and op.confirmation is not None,
                "confirmation_missing",
            )
            ref = plan.policy.pending_task_ref
            require(
                ref is not None
                and (ref.task_id, ref.revision, ref.plan_hash)
                == (op.confirmation.task_id, op.confirmation.revision, op.confirmation.plan_hash),
                "confirmation_binding_changed",
            )
        if op.alternative_group_id:
            require(op.alternative_group_id not in chosen, "multiple_alternatives")
            chosen.add(op.alternative_group_id)
    return handoff
