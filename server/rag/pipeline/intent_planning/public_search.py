"""Search a public question even when an earlier check is unsure about it.

The deterministic checks (context selection, prechecks, rewrite preservation,
routing and handoff) read single words such as "this", "if", "class" or "lab".
That is the right caution before a calendar write or a private read. It is the
wrong reason to refuse a question the planner has already routed to the public
documents: that lane cannot write anything, and role-based filtering still
decides which documents it may read.

So an unsure check is held until planning is done. A public read continues to
search. Every other request receives the held clarification. Blocks for
privacy and unsafe requests are never held.
"""
import re
from dataclasses import replace

from pipeline.campus_pulse import unified_planning
from pipeline.memory.context_selection import ContextStatus
from pipeline.prechecks.schemas import PendingTaskStatus, PreCheckStatus, PrivacyStatus

from .classification import scope
from .schemas import Scope

READ_INTENTS = frozenset({"public_rag", "pulse_query", "hybrid_rag_pulse"})
# These report a changed session or a restricted request, not an unsure reading.
SECURITY_REASONS = frozenset({
    "blocked", "terminal_policy", "stale_scope", "upstream_binding", "restricted_compound",
})
_RESTORED = (
    "query", "folder_plan", "questions", "rag_questions", "standalone_query",
    "standalone_resolved", "followup_type", "prefix_parts",
)


# "cancel it", "move that one to Friday": the thing to change is the reference.
# Only a command counts: "whom must they send it to?" is a question.
_CHANGES_A_REFERENCE = re.compile(
    r"(?:^|[.!?;,]\s*|\b(?:and|then|please|just|now|ok|okay|yes|you|to|let's|lets)\s+)(?<!how to )(?:add|approve|book|cancel|change|confirm|create|delete|disconnect|edit|move|push|remove|"
    r"reschedule|send|share|shift|sync|undo|unsync|update)\s+"
    r"(?:it|that|this|them|those|these|the (?:same|other|first|second|last|former|latter))"
    r"(?:\s+(?:one|class|event|meeting|reminder|session|task|exam))?"
    r"(?=\s*(?:[,.!?]|$)|\s+(?:to|from|on|at|for|by|with|and|please|instead|again|now|today|tomorrow)\b)",
    re.IGNORECASE,
)


def changes_a_reference(query):
    """True when an unresolved reference names what a write would change."""
    return bool(_CHANGES_A_REFERENCE.search(query or ""))


def _policy_is_clear(policy):
    return (
        policy is not None
        and policy.status in (PreCheckStatus.OK, PreCheckStatus.CLARIFICATION)
        and policy.privacy_status is PrivacyStatus.CLEAR
        and not policy.degraded
        and policy.pending_task_ref is None
        and policy.pending_task_status is PendingTaskStatus.NONE
    )


def can_hold(policy, *, calendar_action=None, request_context=None):
    """True when a clarification may wait for the planner's decision."""
    return bool(
        unified_planning()
        and calendar_action is None
        and not getattr(request_context, "pulse_write_only", False)
        and not getattr(request_context, "pulse_draft_id", None)
        and _policy_is_clear(policy)
    )


def remember(state):
    """Keep the planner's public search before later checks rewrite it."""
    plan = state.get("folder_plan") or {}
    context = state.get("request_context")
    if state.get("result") is not None or plan.get("intent") not in READ_INTENTS:
        return
    if plan["intent"] == "public_rag" and state.get("query_type") != "PUBLIC":
        return
    if not can_hold(state.get("precheck_result"), calendar_action=state.get("calendar_action"),
                    request_context=context):
        return
    role = getattr(context, "effective_role", "public")
    texts = (state["query"], *(item["query"] for item in plan.get("sub_queries") or ()))
    if any(scope(text, role) is not Scope.ACCEPTED for text in texts):
        return
    state["public_candidate"] = {
        **{key: state[key] for key in _RESTORED if key in state},
        "prefix_parts": list(state.get("prefix_parts") or ()),
    }


def search_instead(state, reason):
    """Run the remembered public search. Return False when there is none."""
    candidate = state.get("public_candidate")
    if not candidate or reason in SECURITY_REASONS:
        return False
    for key in _RESTORED:
        state.pop(key, None)
    state.update(candidate)
    state.update(result=None, query_type="PUBLIC", public_search=reason,
                 intent_plan=None, execution_handoff=None)
    return True


def without_open_references(context):
    """For a turn that reads the conversation itself."""
    return replace(context, status=ContextStatus.PARTIAL, unresolved_references=(), degraded=False)


def settle_held(state):
    """Apply a held clarification now that the planner has chosen a lane."""
    held = state.get("held_clarification")
    if not held:
        return False
    reason = held["failure_reason"]
    if search_instead(state, reason):
        return True
    if reason.startswith("CONTEXT_"):
        # A tool turn reads the conversation itself, asks for a missing target
        # and confirms every change. Words such as "this week" must not stop it.
        state["selected_context"] = without_open_references(state["selected_context"])
        state["held_clarification"] = None
        return False
    state["result"] = held
    return True
