"""Connect the deterministic boundary to the existing LangGraph lanes."""

from pipeline.google_calendar import CALENDAR_UNAVAILABLE
from pipeline.guardrails.query_guardrail import SAFETY_DENIAL_RESPONSE
from pipeline.intent_planning import public_search
from pipeline.intent_planning.graph import clarify

from .authorization import HandoffError, request_scope, route_available
from .engine import build_handoff
from .schemas import OperationType, Status


def scope_is_current(state):
    handoff = state.get("execution_handoff")
    if handoff is None:
        return True
    try:
        current = request_scope(
            state.get("identity"),
            state.get("request_context"),
            state.get("thread_id"),
            authenticated=state.get("verified_identity", False),
        )
    except HandoffError:
        return False
    return current == handoff.scope


def eligible(state, routes):
    handoff = state.get("execution_handoff")
    if handoff is None or not scope_is_current(state):
        return ()
    questions = state.get("questions") or ()
    return tuple(
        op
        for op in handoff.operations
        if op.route in routes
        and op.query in questions
        and op.status in {Status.READY, Status.CONFIRMATION}
        and route_available(op.route, state.get("identity"))
    )


# Asked for, allowed, and still not carried out in this turn.
_NOT_DONE = {Status.DEPENDENCY, Status.CONDITION, Status.CLARIFICATION, Status.ALTERNATIVE}


def _restricted(state, reason, answer=None):
    out = clarify(state, reason, answer) if answer else clarify(state, reason)
    if reason in {"invalid_request_scope", "stale_scope", "stale_dispatch_scope"}:
        out["result"].update(
            status="failed", needs_clarification=False,
            answer="I could not verify your current access. Please try again. No changes were made.",
        )
    out["result"]["failure_stage"] = "execution_handoff"
    out["result"].setdefault("is_personal_data", False)
    return out


def stop_stale_dispatch(state):
    return _restricted(state, "stale_dispatch_scope")


def attach_handoff(state):
    if state.get("public_search"):
        # The validated plan was set aside; the session must still be current.
        try:
            current = request_scope(
                state.get("identity"), state.get("request_context"), state.get("thread_id"),
                authenticated=state["verified_identity"], refresh_role=True,
            )
        except (HandoffError, KeyError, AttributeError):
            return _restricted(state, "invalid_request_scope")
        return state if current == state.get("handoff_scope") else stop_stale_dispatch(state)
    state = _attach_validated(state)
    if not state.get("public_candidate"):
        return state
    result, handoff = state.get("result") or {}, state.get("execution_handoff")
    stopped = result.get("failure_stage") == "execution_handoff"
    incomplete = not result and handoff is not None and any(
        op.route not in {"public_rag", "pulse_read"} for op in handoff.operations
    )
    if handoff is not None and (stopped or incomplete):
        public_search.search_instead(state, result.get("failure_reason") or "incomplete_public_plan")
    return state


def _attach_validated(state):
    plan = state.get("intent_plan")
    if plan is None:
        return state if state.get("result") is not None else _restricted(state, "missing_validated_plan")
    try:
        raw_query = state["processed_query"].raw_query
        plan_id, expected = state["handoff_turn_id"], state["handoff_scope"]
        current = request_scope(
            state.get("identity"),
            state.get("request_context"),
            state.get("thread_id"),
            authenticated=state["verified_identity"],
            refresh_role=True,
        )
    except (HandoffError, KeyError, AttributeError):
        return state if state.get("result") is not None else _restricted(state, "invalid_request_scope")
    handoff = build_handoff(
        plan,
        plan_id=plan_id,
        expected_scope=expected,
        current_scope=current,
        identity=state.get("identity"),
        compound=state.get("compound_analysis"),
        policy=state.get("precheck_result"),
        raw_query=raw_query,
        card=state.get("calendar_action"),
    )
    state["execution_handoff"] = handoff
    if handoff.terminal_status == "blocked" and state.get("result") is None:
        state["result"] = {
            "answer": SAFETY_DENIAL_RESPONSE,
            "sources": [],
            "is_guardrail": True,
            "status": "flagged",
        }
        return state
    if handoff.terminal_status:
        return (
            state
            if state.get("result") is not None
            else _restricted(
                state,
                reason := next(iter(handoff.reason_codes), handoff.terminal_status),
                # A typed "yes" cannot show which version of a changed plan it approves.
                "This plan was changed. Please use the Confirm button on the latest version."
                if reason == "revised_card_required" else None,
            )
        )
    active = [op for op in handoff.operations if op.route]
    if not active:
        if handoff.denied_operation_ids:
            if not handoff.scope.owner:
                return _restricted(state, "verified_identity_required", "Sign in to use this feature.")
            if not handoff.scope.calendar_enabled and any(
                a.action in {"sync", "unsync"} for op in handoff.operations for a in op.arguments
            ):
                return _restricted(state, "calendar_sync_disabled", CALENDAR_UNAVAILABLE)
            return _restricted(
                state,
                "protected_route_unavailable",
                "I couldn't verify access to the requested information or action.",
            )
        return (
            state
            if state.get("result") is not None
            else _restricted(
                state,
                next(
                    (op.reason_codes[-1] for op in handoff.operations if op.reason_codes), "route_unavailable"
                ),
            )
        )
    left_out = [op.query for op in handoff.operations if op.route is None and op.status in _NOT_DONE]
    # Independent safe reads may continue when another part is left out.
    if state.get("result") is not None:
        if not (
            state["result"].get("failure_stage") == "intent_planning"
            and (
                left_out
                and all(op.operation_type is OperationType.READ for op in active)
                or any("argument_clarification_only" in op.reason_codes for op in active)
            )
        ):
            return state
        state["result"] = None
    if left_out:
        parts = " and ".join(f"“{part.rstrip(' .?!')}”" for part in left_out)
        state.setdefault("prefix_parts", []).append(
            f"I haven't done this part yet: {parts}. Please send it as a message of its own, with all the details. "
            "No changes were made."
        )
    state["questions"] = list(dict.fromkeys(op.query for op in active))
    state["standalone_query"] = " ".join(state["questions"])
    state["rag_questions"] = [op.query for op in active if op.route == "public_rag"]
    folder = state.get("folder_plan") or {}
    if folder.get("intent") == "public_rag":
        # The planner's own entity is the full name ("B.Tech Aerospace
        # Engineering"). A pattern match may hold only its first word.
        planned = {
            item["query"]: item
            for item in (state.get("public_candidate") or {}).get("folder_plan", {}).get("sub_queries") or ()
        }

        def search_item(op):
            entities = {
                k: v for k, v in op.target_refs
                if k in {"faculty_name", "program_name", "course_code", "event_name"}
            }
            item = planned.get(op.query) or {}
            return {"query": op.query, "folders": list(op.folder_candidates),
                    "entities": {**entities, **(item.get("entities") or {})}}

        state["folder_plan"] = {
            **folder, "sub_queries": [search_item(op) for op in active if op.route == "public_rag"],
        }
    if all(op.operation_type is OperationType.READ for op in active) and any(
        op.route is None for op in handoff.operations
    ):
        state["query"] = state["standalone_query"]
    return state


def allow_pulse_confirmation(state):
    """Campus Pulse uses the authenticated actor and atomic draft-store workflow."""
    from pipeline.campus_pulse import author, moderator
    from pipeline.prechecks.schemas import PreCheckStatus, PrivacyStatus

    context = state.get("request_context")
    if not getattr(context, "pulse_draft_id", None):
        # The contribution front door also returns moderation-only responses.
        return True
    scope = state.get("handoff_scope")
    policy = state.get("precheck_result")
    if (
        scope
        and scope.owner
        and getattr(context, "pulse_thread", None) == scope.thread
        and author(context.identity)
        and moderator.command(state["query"])
        and policy.status is not PreCheckStatus.BLOCKED
        and policy.privacy_status is PrivacyStatus.CLEAR
        and not policy.degraded
    ):
        return True
    _restricted(state, "pulse_authorization", "Please confirm the draft in its original signed-in chat.")
    return False
