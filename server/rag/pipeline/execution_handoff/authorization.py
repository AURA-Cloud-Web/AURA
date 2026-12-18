"""Bind trusted request identity and current calendar task state to a handoff."""

import hashlib
import os
import re
from datetime import datetime, timezone

from pipeline.campus_pulse import author
from pipeline.campus_pulse import enabled as pulse_enabled
from pipeline.google_calendar import calendar_sync_enabled
from pipeline.intent_planning import Scope
from pipeline.intent_planning.classification import scope as query_scope
from pipeline.prechecks.schemas import TargetScope
from pipeline.timetable import plan_builder, task_store
from pipeline.timetable.planning_schemas import (
    EXTERNAL_CALENDAR_WRITE_ACTIONS,
    MUTATING_ACTION_TYPES,
    PlanStatus,
    TaskRecord,
)

from .schemas import RequestScope, TaskBinding

AUTH_ROLES = frozenset({"student", "faculty", "admin"})
_APPROVAL = re.compile(
    r"(?:(?:yes|yep|yeah|yup|ok(?:ay)?|sure)[\s,]+)?"
    r"(?:yes|yep|yeah|yup|ok(?:ay)?|sure|confirm(?:ed)?|approve|proceed|go ahead|"
    r"apply(?: it)?|do it|(?:confirm|approve) (?:the )?calendar plan)[.!?\s]*",
    re.IGNORECASE,
)
_PENDING = {PlanStatus.PENDING, PlanStatus.READY, PlanStatus.WAITING_FOR_CONFIRMATION}
_CARD_FIELDS = {
    "taskId",
    "planRevision",
    "planHash",
    "decision",
    "note",
    "goalId",
    "goalRevision",
    "slotIndex",
}
_PULSE_ROUTES = {"pulse_contribute", "pulse_read"}


class HandoffError(ValueError):
    """A named fail-closed decision safe for internal diagnostics."""


def require(condition, code):
    if not condition:
        raise HandoffError(code)


def request_scope(identity, context, thread, *, authenticated=True, refresh_role=False):
    if context is not None:
        require(getattr(context, "identity", None) is identity, "identity_mismatch")
    thread = thread or getattr(context, "pulse_thread", None)
    role = getattr(identity, "role", None) or "guest"
    owner = getattr(identity, "erp_id", None)
    owner = str(owner) if owner and authenticated and role in AUTH_ROLES else None
    effective = str(getattr(context, "effective_role", None) or "public") if owner else "public"
    if refresh_role and owner and role in {"faculty", "admin"}:
        from api.request_context import RequestContext

        if isinstance(context, RequestContext):
            from access_control import resolve_effective_role

            try:
                effective = resolve_effective_role(identity)
            except Exception as exc:
                raise HandoffError("role_refresh_failed") from exc
    return RequestScope(
        owner,
        str(thread) if thread else None,
        role if owner else "guest",
        effective,
        getattr(context, "institution_id", None),
        getattr(context, "academic_scope", None) if owner else None,
        os.getenv("AURA_POLICY_VERSION", "2.2"),
        calendar_sync_enabled(),
        pulse_enabled(),
    )


def route_available(route, identity):
    if route in _PULSE_ROUTES:
        return pulse_enabled() and (route != "pulse_contribute" or bool(author(identity)))
    return True


def authorized(scope, target_scope):
    return bool(scope.owner) and scope.role in AUTH_ROLES and target_scope is not TargetScope.OTHER


def _live_task(task, reference, scope, now):
    require(isinstance(task, TaskRecord), "task_not_found")
    require(task.erp_id == scope.owner, "task_owner")
    require(task.thread_id == scope.thread, "task_thread")
    expiry = task_store._parse_dt(task.expires_at)
    require(expiry is not None and expiry > now, "task_expired")
    require(task.expires_at == reference.expires_at, "task_expiry_changed")
    require(
        task.task_id == reference.task_id
        and task.current_revision == reference.revision
        and task.current_plan.revision == reference.revision,
        "task_revision",
    )
    plan = task.current_plan
    require(
        task.plan_hash == reference.plan_hash == plan.plan_hash == plan_builder.compute_plan_hash(plan),
        "task_arguments",
    )
    require(
        plan.user_role == scope.role and plan.erp_id == scope.owner and plan.task_id == task.task_id,
        "task_scope",
    )
    return plan


def bind_task(reference, scope, identity, query, card, *, load_task=None, clock=None):
    require(scope.owner and scope.thread, "task_scope")
    load_task = load_task or (
        lambda task_id, owner: task_store.get_task(task_id, owner, include_expired=True)
    )
    now = (clock or (lambda: datetime.now(timezone.utc)))()
    require(now.tzinfo is not None, "invalid_clock")
    task = load_task(reference.task_id, scope.owner)
    plan = _live_task(task, reference, scope, now)
    decision = "confirm"
    arguments = []
    if card is not None:
        require(isinstance(card, dict) and set(card) <= _CARD_FIELDS, "card_fields")
        decision = card.get("decision")
        require(
            type(card.get("planRevision")) is int
            and card["planRevision"] == reference.revision
            and card.get("taskId") == reference.task_id,
            "card_revision",
        )
        require(card.get("planHash") in (None, reference.plan_hash), "card_arguments")
        require(
            card.get("goalId") in (None, plan.goal_id)
            and card.get("goalRevision") in (None, plan.goal_revision),
            "card_goal",
        )
        require(
            decision in {"confirm", "approve", "cancel", "reject", "modify", "alternatives"}, "card_decision"
        )
        if "note" in card:
            note = card["note"]
            require(
                decision in {"modify", "alternatives", "reject", "cancel"}
                and isinstance(note, str)
                and len(note) <= 2000,
                "card_arguments",
            )
            require(
                query_scope(note, scope.effective_role) not in {Scope.UNSAFE, Scope.RESTRICTED},
                "card_note_restricted",
            )
            arguments.append(("note", note))
        if "slotIndex" in card:
            index = card["slotIndex"]
            require(
                decision == "alternatives" and type(index) is int and 0 <= index < len(plan.alternatives),
                "card_slot",
            )
            arguments.append(("slotIndex", index))
    if card is None and not _APPROVAL.fullmatch(query.strip()):
        if re.fullmatch(
            r"(?:cancel(?: it| the plan)?|no|reject|discard|never mind)[.!?\s]*", query.strip(), re.IGNORECASE
        ):
            decision = "cancel"
        else:
            from pipeline.timetable.agent import (
                _PHASE2_FOLLOWUP_RE,
                _PHASE4_SLOT_SELECTION_RE,
            )

            amend = _PHASE2_FOLLOWUP_RE.search(query)
            choose_slot = plan.booking_draft and _PHASE4_SLOT_SELECTION_RE.search(query)
            require(
                amend or choose_slot or task.status is PlanStatus.WAITING_FOR_CLARIFICATION,
                "current_approval_required",
            )
            decision = "modify"
            arguments.append(("note", query))
    if decision in {"confirm", "approve"}:
        require(bool(_APPROVAL.fullmatch(query.strip())), "current_approval_required")
        require(card is not None or task.current_revision == 1, "revised_card_required")
        require(task.status in _PENDING, "task_not_confirmable")
        require(task.confirmation_status == "PENDING", "task_replayed")
        require(plan.confirmation_required, "task_requires_no_confirmation")
        require(
            scope.calendar_enabled
            or not any(a.action_type in EXTERNAL_CALENDAR_WRITE_ACTIONS for a in plan.planned_actions),
            "calendar_unavailable",
        )
        plan_builder.validate_plan(plan, identity)
    else:
        require(task.status in _PENDING | {PlanStatus.WAITING_FOR_CLARIFICATION}, "task_closed")
        require(task.confirmation_status != "CONFIRMED", "task_replayed")
    receipts = tuple(
        hashlib.sha256(
            f"{scope.owner}:{task.task_id}:{task.current_revision}:{a.action_id}".encode()
        ).hexdigest()
        for a in plan.planned_actions
        if a.action_type in MUTATING_ACTION_TYPES
    )
    return TaskBinding(
        task.task_id,
        task.current_revision,
        task.plan_hash,
        task.expires_at,
        decision,
        receipts,
        tuple(arguments),
    )
