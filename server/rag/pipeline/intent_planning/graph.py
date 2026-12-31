"""Adapt both planning modes to one validation boundary before dispatch."""

import re
from dataclasses import replace

from pipeline.compound_detection.schemas import CompoundAnalysis
from pipeline.guardrails.query_guardrail import (
    OFF_TOPIC_RESPONSE,
    SAFETY_DENIAL_RESPONSE,
    Verdict,
)
from pipeline.input_processing.schemas import ProcessedQuery
from pipeline.memory.context_selection.schemas import SelectedContext
from pipeline.prechecks.calendar_precheck import is_public_calendar_document
from pipeline.prechecks.schemas import PreCheckResult
from pipeline.understanding import (
    ContextualUnderstandingEngine,
    FollowUpType,
    UnderstandingResult,
)

from . import public_search
from .classification import permitted
from .intent_engine import build_plan
from .schemas import Intent, Scope


def clarify(
    state, reason, answer="Please clarify the request and any missing details. No changes were made."
):
    state["result"] = {
        "answer": answer,
        "sources": [],
        "needs_clarification": True,
        "status": "needs_clarification",
        "failure_stage": "intent_planning",
        "failure_reason": reason,
    }
    return state


# "Set up my personal timetable", "set my section to B", "mera timetable set karo".
_SETUP_TARGET = (
    r"(?:(?:personal|own|class|weekly|college)\s+)*(?:time\s?table|section|branch|batch|(?:lab|tutorial)\s+group|electives?)"
    r"\b(?!\s+(?:class|exam|reminder|alarm|event|meeting|deadline)s?\b)"
)
_TIMETABLE_SETUP = re.compile(
    rf"\bset(?:\s*up)?\s+(?:(?:my|the)\s+)?{_SETUP_TARGET}"
    rf"|\b{_SETUP_TARGET}\s+(?:ko\s+)?set(?:\s*up)?\s+(?:kar|kr)",
    re.IGNORECASE,
)
_NEGATED = re.compile(r"\b(?:don['’]?t|do\s+not|never|mat|nahi)\b", re.IGNORECASE)
TIMETABLE_SETUP_ANSWER = (
    "Sure. I need your programme, branch, year, semester, section, lab or tutorial group, and electives. "
    "Choose them in the [timetable setup form](/dashboard?setup=timetable). It lists only the options for "
    "your batch, and your timetable updates when you save. Nothing has changed yet."
)


def asks_timetable_setup(text):
    """True for a request to set up the student's own timetable, which the setup form does."""
    return bool(_TIMETABLE_SETUP.search(text or "") and not _NEGATED.search(text))


def validate_state(state):
    result, held = state.get("result"), state.get("held_clarification")
    if (result and held and held["failure_stage"] == "planning"
            and result.get("status") == "failed" and result.get("failure_stage") == "planning"):
        # Planning failed, but the student can still be told to sign in.
        state["result"] = held
    if state.get("result") is not None or state.get("public_search"):
        return state
    public_search.remember(state)
    if public_search.settle_held(state):
        return state
    state = _validate_plan(state)
    result = state.get("result") or {}
    unsure = result.get("needs_clarification") and result.get("failure_stage") in ("intent_planning", "planning")
    # The planner read the whole question. A keyword match on one word of it
    # ("lab", "schedule") cannot turn a public search into a private request.
    rerouted = not result and (state.get("folder_plan") or {}).get("intent") not in public_search.READ_INTENTS
    if unsure or rerouted:
        public_search.search_instead(state, result.get("failure_reason") or "private_keyword")
    return state


def _validate_plan(state):
    query = state["query"]
    compound, policy = state.get("compound_analysis"), state.get("precheck_result")
    if (
        not isinstance(compound, CompoundAnalysis)
        or not isinstance(policy, PreCheckResult)
        or not isinstance(state.get("processed_query"), ProcessedQuery)
        or not isinstance(state.get("selected_context"), SelectedContext)
    ):
        return clarify(state, "missing_upstream")
    folder = state.get("folder_plan") or {}
    draft = state.get("planner_draft")
    result = state.get("understanding_result")
    if result is None:
        # Legacy Understanding and deterministic calendar short circuits.
        questions = state.get("questions") or []
        if questions and state.get("standalone_resolved"):
            result = ContextualUnderstandingEngine.adapt_unified_plan(
                query,
                {"sub_queries": [{"query": q} for q in questions]},
                compound_analysis=compound,
                selected_context=state["selected_context"],
            )
            if state.get("followup_type") == "transform_previous":
                result = replace(
                    result,
                    followup_type=FollowUpType.TRANSFORMATION,
                    question_records=tuple(
                        replace(q, followup_type=FollowUpType.TRANSFORMATION) for q in result.question_records
                    ),
                )
        else:
            result = ContextualUnderstandingEngine.exact_questions(query, compound, policy)
        state["understanding_result"] = result
    if not isinstance(result, UnderstandingResult) or result.raw_query != query:
        return clarify(state, "invalid_understanding")
    verdict = state.get("safety_verdict")
    role = getattr(state.get("request_context"), "effective_role", "public")
    kept = state.get("questions") or []
    excluded = tuple(q for q in result.questions if kept and q not in kept and state.get("scope_recheck"))
    plan = build_plan(
        result,
        processed_query=state["processed_query"],
        selected_context=state["selected_context"],
        precheck_result=policy,
        compound_analysis=compound,
        draft=draft,
        role=role,
        safety=verdict.value.lower() if isinstance(verdict, Verdict) else None,
        excluded=excluded,
        lane=folder.get("intent") if folder.get("intent") in ("personal", "timetable") else None,
        # Set only by our own rule, nodes.review_plan. Then the student is writing a review.
        reviewing=bool(folder.get("review_message")),
    )
    state["intent_plan"] = plan
    if plan.terminal_status == "blocked":
        state["result"] = {
            "answer": SAFETY_DENIAL_RESPONSE,
            "sources": [],
            "is_guardrail": True,
            "status": "flagged",
            "failure_reason": "UNSAFE_QUERY",
        }
        return state
    if (
        policy.reason_codes == ("CALENDAR_ARGUMENTS_INCOMPLETE",)
        and len(plan.questions) == 1
        and plan.questions[0].intent in (Intent.TIMETABLE, Intent.PERSONAL)
        and plan.questions[0].requires_confirmation
        and not policy.prohibited_actions
        and not state.get("calendar_action")
        and not policy.pending_task_ref
        and plan.questions[0].scope_status == Scope.UNKNOWN
        and not plan.questions[0].condition_refs
        and not plan.questions[0].alternative_group_id
    ):
        # Existing calendar planner owns clarification cards and previews.
        # Keep the operation unroutable and supply only the exact raw request.
        state.update(
            questions=[query],
            standalone_query=query,
            standalone_resolved=False,
            folder_plan={"intent": "timetable"},
        )
        return state
    if (
        role == "student"
        and not plan.terminal_status
        and plan.requires_clarification
        and len(plan.questions) == 1
        and not policy.prohibited_actions
        and asks_timetable_setup(query)
    ):
        # "Set" names no known calendar action, so this would only be told to clarify.
        state["result"] = {"answer": TIMETABLE_SETUP_ANSWER, "sources": [], "is_personal_data": True}
        return state
    if plan.terminal_status or plan.requires_clarification:
        clarify(state, next(iter(plan.reason_codes or policy.reason_codes), "unresolved_operation"))
        if "VERIFIED_IDENTITY_REQUIRED" in policy.reason_codes:
            state["result"].update(
                failure_stage="planning",
                is_personal_data=False,
                answer="Please sign in to access your personal information.",
            )
        return state
    accepted = [q for q in plan.questions if q.route]
    if not accepted:
        return clarify(state, "excluded_questions", OFF_TOPIC_RESPONSE)
    if plan.excluded_questions:
        if any(q.requires_authorization for q in accepted) or folder.get("pulse_filter"):
            return clarify(state, "restricted_compound")
        state.setdefault("prefix_parts", []).append("I skipped the restricted or out-of-scope part.")
    state["questions"] = [q.standalone_query for q in accepted]
    state["standalone_query"] = " ".join(state["questions"])
    state["standalone_resolved"] = True
    if (
        len(accepted) == 1
        and accepted[0].route == "public_rag"
        and is_public_calendar_document(query)
        and not plan.excluded_questions
    ):
        folder = {"intent": "public_rag"}
        state["query_type"] = "PUBLIC"
    if plan.excluded_questions:
        # Preserve plan.raw_query for audit. No excluded clause may reach a downstream query.
        state["query"] = state["standalone_query"]
    if folder.get("intent") == "public_rag":
        # Retrieval receives only accepted, validated questions and hints.
        if any(q.intent != Intent.PUBLIC for q in accepted):
            state["folder_plan"] = {"intent": "personal"}
            state["query_type"] = "PERSONAL"
            state["rag_questions"] = []
        else:
            existing_by_query = {
                sq.get("query"): sq
                for sq in (folder.get("sub_queries") or ())
                if isinstance(sq, dict) and isinstance(sq.get("query"), str)
            }
            allowed_keys = {"faculty_name", "program_name", "course_code", "event_name", "semester"}

            def _build_entities(refs, orig_sq):
                grouped: dict[str, list[str]] = {}
                for k, v in refs:
                    if k not in allowed_keys:
                        continue
                    vals = list(v) if isinstance(v, (list, tuple)) else [v]
                    bucket = grouped.setdefault(k, [])
                    for item in vals:
                        if isinstance(item, str) and item.strip() and item not in bucket:
                            bucket.append(item)
                if isinstance(orig_sq, dict):
                    for k, v in (orig_sq.get("entities") or {}).items():
                        if k not in allowed_keys:
                            continue
                        vals = list(v) if isinstance(v, (list, tuple)) else [v]
                        bucket = grouped.setdefault(k, [])
                        for item in vals:
                            if isinstance(item, str) and item.strip() and item not in bucket:
                                bucket.append(item)
                return {k: (v[0] if len(v) == 1 else v) for k, v in grouped.items()}

            def _build_folders(q, orig_sq):
                folders = list(q.folder_candidates)
                if isinstance(orig_sq, dict):
                    for f in orig_sq.get("folders") or ():
                        if isinstance(f, str) and permitted(f, role) and f not in folders:
                            folders.append(f)
                return folders

            state["rag_questions"] = state["questions"]
            state["folder_plan"] = {
                **folder,
                "sub_queries": [
                    {
                        "query": q.standalone_query,
                        "folders": _build_folders(q, existing_by_query.get(q.standalone_query)),
                        "entities": _build_entities(q.entity_refs, existing_by_query.get(q.standalone_query)),
                    }
                    for q in accepted
                ],
            }
    return state


def enforce_protected(state, text, classification):
    """A late legacy classifier failure defaults to PUBLIC. Prevent that downgrade."""
    plan = state.get("intent_plan")
    if plan and any(
        q.standalone_query == text and q.intent in (Intent.PERSONAL, Intent.TIMETABLE) for q in plan.questions
    ):
        return {**classification, "type": "PERSONAL"}
    return classification


def eligible_for_tools(state, text=None):
    plan = state.get("intent_plan")
    if plan is None:
        return True
    candidates = (text,) if text is not None else state.get("questions", ())
    return any(
        q.standalone_query in candidates
        and q.intent in (Intent.PERSONAL, Intent.TIMETABLE)
        and (
            q.route
            or (plan.policy.reason_codes == ("CALENDAR_ARGUMENTS_INCOMPLETE",) and q.requires_confirmation)
        )
        for q in plan.questions
    )
