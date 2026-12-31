"""
AuraChatGraph — LangGraph implementation of the Agent Orchestrator.

The architecture doc (`AURA System Architecture and Working.pdf`, §6)
describes the Agent Orchestrator as a LangGraph-driven state machine that
decides which information to collect (guardrails → classification →
access control → retrieval → generation) before ever calling the
language model. `pipeline.aura_chat.AuraChat` implemented that same 7-step
flow as a hand-written sequence of `if`/`return` statements; this module
reimplements it as an explicit `StateGraph` with one node per pipeline
stage and conditional edges for every early-exit branch (unsafe query,
wellness flag, greeting, guest-on-personal-path, strict-guardrail failure,
personal records unavailable, empty retrieval).

Every node delegates to the *same* collaborator objects AuraChat uses
(`QueryGuardrail`, `WellnessGuardrail`, `PersonalQueryClassifier`,
`RetrievalPipeline`, `AnswerGenerator`) —
this file only reorganises the control flow into a graph, it does not
reimplement any of the underlying business logic.

`rag.py` (the `AURA` facade used by the FastAPI layer) instantiates this
class instead of `AuraChat` directly. `AuraChat` itself is left in place
unmodified as the reference implementation / fallback.
"""

import re
import threading
from functools import wraps
from typing import Optional, TypedDict, Any

from langgraph.graph import StateGraph, END

from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from pipeline.retrieval.query_understanding import (
    FOLLOWUP_TRANSFORM,
    QueryUnderstanding,
    heuristic_split,
    looks_compound,
)
from pipeline.multi_question import (
    compose_answer,
    merge_classifications,
    merge_extras,
    previous_assistant_answer,
)
from pipeline.generation.answer_generator import (
    AnswerGenerator,
    filter_sources_by_citations,
    log_soft_failure,
    strip_sources_marker,
)
from pipeline.guardrails.query_guardrail import (
    OFF_TOPIC_RESPONSE,
    QueryGuardrail,
    SAFETY_DENIAL_RESPONSE,
    Verdict,
    last_reply_was_empty,
)
from pipeline.guardrails.wellness_guardrail import (
    WellnessGuardrail, crisis_reply, wellness_result, with_support_line,
)
from pipeline.latency_tracker import track_segment
from pipeline.execution_routing.response_pipeline import (
    contains_response_credential, finalize_chat_result, seal_graph_response,
)
from pipeline.performance.contracts import InferenceTask, TaskType
from pipeline.performance.profiling import current_trace, profile_graph, profiled, track

from personal_query_classifier import PersonalQueryClassifier

from pipeline.campus_pulse import enabled as pulse_enabled, unified_planning
from pipeline.campus_pulse import nodes as pulse
from pipeline.model_call_budget import BUSY_MESSAGE, check_client_connected
from pipeline.google_calendar import CALENDAR_UNAVAILABLE, calendar_sync_enabled
from pipeline.aura_chat import (
    GENERIC_DENIAL,
    ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE,
    RETRIEVAL_FAILURE_RESPONSE,
    PERSONAL_DATA_SYSTEM_ADDENDUM,
    is_greeting_or_meta,
)
from pipeline.timetable.agent import (
    SCOPE_PERSONAL,
    SCOPE_PERSONAL_ACTIONS,
    SCOPE_PUBLIC_TIMETABLE,
    TimetableAgent,
    _required_calendar_tool,
    _is_calendar_unsync_intent,
    _is_phase2_calendar_query,
    _has_pending_phase2_task_for_turn,
    _should_route_to_phase2,
    _is_timetable_edit_confirmation,
    _is_timetable_edit_intent,
    _CALENDAR_SYNC_FOLLOWUP_RE,
    _CALENDAR_WORD_PAT,
    _previous_assistant,
    is_cohort_timetable_query,
    is_own_timetable_followup,
    is_own_timetable_query,
)
from pipeline.timetable.calendar_query_normalizer import (
    NormalizedIntentType,
    UNSUPPORTED_CALENDAR_REASONS,
    _detect_invalid_calendar_date,
    is_calendar_or_timetable_candidate,
    normalize_calendar_query,
)
from api.request_context import RequestContext


# Keyword gate for the in-chat calendar-sync path (_n_personal_tools). Kept
# deliberately narrow: only calendar/schedule *sync* requests are routed to the
# tool agent, so ordinary personal lookups ("what's my timetable today",
# "my CGPA") never leave the curated personal path. Over-triggering is safe —
# the actions scope exposes no record tools, so a non-matching query calls no tool and
# falls through — but keeping it tight avoids a needless extra LLM call.
_CALENDAR_KEYWORD_RE = re.compile(rf"\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b", re.IGNORECASE)
_SCHEDULE_ACTION_RE = re.compile(
    rf"\b(?:add|sync|put|export|save|push|import|transfer|mirror|update)\b"
    rf".{{0,50}}\b(?:schedule|time\s*table|classes?|{_CALENDAR_WORD_PAT})\b"
    rf"|\b(?:schedule|time\s*table|classes?)\b.{{0,40}}\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b"
    rf"|\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b.{{0,40}}\b(?:sync|export|import|update)\b",
    re.IGNORECASE,
)
_LOW_RISK_TIMETABLE_SYNC_RE = re.compile(
    rf"^\s*(?:please\s+)?(?:"
    rf"(?:sync|export|add|put|save|push|import|transfer|mirror|update)\s+"
    rf"(?:this\s+to\s+)?(?:my\s+)?"
    rf"(?:time\s*table|schedule|classes?)(?:\s+(?:to|with|into|on)\s+"
    rf"(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT})?"
    rf"|(?:sync|update)\s+(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT}"
    rf"(?:\s+(?:with|to|from)\s+(?:my\s+)?(?:time\s*table|schedule|classes?))?"
    rf"|(?:sync|add|export|push|import)\s+(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT}\s+"
    rf"(?:with|to|from)\s+(?:my\s+)?(?:time\s*table|schedule|classes?)"
    rf")\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_LOW_RISK_TIMETABLE_FETCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:fetch|get|read|use|take)\b.{0,40}"
    r"\b(?:from\s+)?(?:my\s+)?time\s*table\b[\s.!?]*$",
    re.IGNORECASE,
)
_LOW_RISK_CONFIRMATION_RE = re.compile(
    r"^\s*(?:(?:yes|yep|yeah|yup|sure|ok(?:ay)?)[,\s]+)?"
    r"(?:yes|yep|yeah|yup|sure|ok(?:ay)?|confirm(?:ed)?|proceed|"
    r"go\s+ahead|go\s+for\s+it|do\s+it(?:\s+for\s+me)?|do\s+that|"
    r"please(?:\s+do(?:\s+it(?:\s+for\s+me)?)?)?|please\s+proceed|sync\s+it)"
    r"(?:\s+(?:the\s+)?(?:sync(?:hronization|ing)?|changes?|updates?|edits?|timetable))?"
    r"[\s.!]*$",
    re.IGNORECASE,
)
_CALENDAR_CONNECT_RE = re.compile(
    rf"\b(?:connect|link|authorize|authorise|enable|integrate|pair|bind|"
    rf"set\s*up|setup)\b.{{0,40}}\b(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT}\b"
    rf"|\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b.{{0,40}}\b(?:connect|link|authorize|authorise|"
    rf"enable|integrate|pair|bind|set\s*up|setup)\b"
    rf"|\b(?:log|sign)\s+in\s+(?:to\s+)?(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT}\b",
    re.IGNORECASE,
)
_CALENDAR_DISCONNECT_RE = re.compile(
    rf"\b(?:disconnect|unlink|revoke|unpair|unbind|detach)\b.{{0,40}}\b(?:my\s+)?(?:google\s+)?{_CALENDAR_WORD_PAT}\b"
    rf"|\b(?:google\s+)?{_CALENDAR_WORD_PAT}\b.{{0,40}}\b(?:disconnect|unlink|revoke|unpair|unbind|detach)\b",
    re.IGNORECASE,
)
_ORPHAN_CANCEL_NEGATION_RE = re.compile(
    r"^\s*(?:(?:no|nope|nah|actually|wait)[,\s]+)?"
    r"(?:don'?t\s+do\s+(?:that|it)|cancel(?:\s+(?:that|it|the\s+(?:sync(?:hronization)?|change|edit|action|plan)))?|"
    r"never\s*mind|abort|stop(?:\s+(?:that|it))?|forget\s+(?:that|it))"
    r"(?:\s*[.!?]+\s*(?:actually|wait|but)[,\s]+(?:do\s+not|don'?t)\s+(?:cancel|do|sync)\s+(?:that|it))?"
    r"[\s.!?]*$"
    r"|^\s*(?:go\s+ahead|proceed|confirm(?:\s+it)?|i\s+confirm\s+(?:the\s+)?preview)[,\s]+(?:but|except|yet)\s+"
    r"(?:do\s+not|don'?t|not)\s+(?:the\s+)?(?:sync|changes?|updates?|edits?|it)[\s.!?]*$",
    re.IGNORECASE,
)
_CONTRADICTORY_SYNC_NEGATION_RE = re.compile(
    r"\b(?:"
    r"(?:sync|go\s+ahead|confirm(?:\s+the\s+preview)?|proceed|apply)\b.{0,55}\b(?:but|except|yet|without)\s+"
    r"(?:do\s+not|don'?t|not\s+to|not\s+(?:the|any))\s+(?:sync|changes?|updates?|edits?|entries|it)"
    r"|(?:do\s+not|don'?t)\s+sync\b.{0,50}\bsync\b"
    r"|cancel\s+(?:it|that)\b.{0,30}\b(?:actually|wait|but)\b.{0,20}\b(?:do\s+not|don'?t)\s+cancel"
    r")\b",
    re.IGNORECASE,
)
_CONFIRM_AND_DISCONNECT_RE = re.compile(
    r"(?:\bconfirm\b.{0,65}\b(?:disconnect|unlink|revoke|unpair|unbind|detach)\b.{0,30}\bcalendar\b"
    r"|\b(?:disconnect|unlink|revoke|unpair|unbind|detach)\b.{0,30}\bcalendar\b.{0,65}\bconfirm\b)",
    re.IGNORECASE,
)

PERSONAL_RECORDS_UNAVAILABLE_RESPONSE = (
    "Personal grades, attendance, CGPA and fee records are unavailable in AURA. "
    "Please check them on the university ERP portal. I can still help with your "
    "timetable and with university rules, programmes and policies."
)


_PRIVATE_SCOPE_HINT_RE = re.compile(
    r"\b(?:my|mine|cgpa|cpi|grades?|marks|attendance|fee\s+dues|home\s+address|personal\s+phone|"
    r"mobile\s+number|phone\s+number|hostel\s+room|password|disciplinary|medical\s+record)\b",
    re.IGNORECASE,
)

_DAU_TOPIC_ANCHOR = (
    r"(?:\b(?:DAU|DA-?IICT|Dhirubhai\s+Ambani\s+(?:University|Institute))\b"
    r"|ધીરુભાઈ\s+અંબાણી\s+(?:યુનિવર્સિટી|સંસ્થા)|धीरूभाई\s+अंबानी\s+(?:विश्वविद्यालय|संस्थान))"
)

_BROAD_CAMPUS_TOPIC_FOLDERS = (
    (
        re.compile(
            rf"^(?=[\s\S]*{_DAU_TOPIC_ANCHOR})[\s\S]*(?:સ્પોર્ટ્સ|રમતગમત|લાઇબ્રેરી|પુસ્તકાલય|કેમ્પસ|કૅમ્પસ|ક્લસ્ટર|કમ્પ્યુટ|કમ્પ્યુટર|હોસ્ટેલ|છાત્રાલય|ઇન્ફ્રાસ્ટ્રક્ચર|खेल\s*परिसर|खेलकूद|पुस्तकालय|लाइब्रेरी|कैंपस|परिसर|क्लस्टर|कंप्यूट|कंप्यूटर|छात्रावास|हॉस्टल|अवसंरचना)",
            re.I,
        ),
        ["infrastructure", "student_services", "policies"],
    ),
    (
        re.compile(
            rf"^(?=[\s\S]*{_DAU_TOPIC_ANCHOR})[\s\S]*(?:નીતિ|ઈ-ગવર્નન્સ|ઇ-ગવર્નન્સ|ગવર્નન્સ|પર્યાવરણ|ઊર્જા|ઉર્જા|નિયમ(?:ો)?|સમિતિ|नीति|ई-गवर्नेंस|गवर्नेंस|पर्यावरण|ऊर्जा|नियम(?:ावली)?|समिति)",
            re.I,
        ),
        ["policies", "student_services"],
    ),
    (
        re.compile(
            rf"^(?=[\s\S]*{_DAU_TOPIC_ANCHOR})[\s\S]*(?:અભ્યાસક્રમ|કોર્સ|શૈક્ષણિક|સેમેસ્ટર|ડિગ્રી|પરીક્ષા|પ્રવેશ|ફી|શિષ્યવૃત્તિ|સંશોધન|પ્રોફેસર|ફેકલ્ટી|પ્લેસમેન્ટ|पाठ्यक्रम|कोर्स|शैक्षणिक|सेमेस्टर|डिग्री|परीक्षा|प्रवेश|फीस|शुल्क|छात्रवृत्ति|शोध|अनुसंधान|प्रोफेसर|फैकल्टी|प्लेसमेंट)",
            re.I,
        ),
        ["academics", "admissions"],
    ),
    (re.compile(r"\b(?:seed\s+grant|research\s+grant|patent\s+policy)\b", re.I), ["research", "policies"]),
    (re.compile(r"\b(?:scholarships?|fellowships?|financial\s+aid|fee\s+waiver)\b", re.I), ["admissions"]),
    (re.compile(
        r"\b(?:intake|admission\s+requirements?|admissions?|"
        r"how\s+(?:do\s+i|to)\s+apply(?:\s+for)?(?:\s+the\s+(?:next\s+)?intake|\s+to\s+dau)?|"
        r"application\s+(?:process|deadline|dates?|portal|form))\b", re.I
    ), ["admissions", "student_services"]),
    (re.compile(r"\b(?:consultancy\s+policy|course\s+file\s+template)\b", re.I), ["policies", "academics"]),
    (re.compile(r"\b(?:medical\s+leave|sick\s+leave|leave\s+policy|leave\s+of\s+absence)\b", re.I), ["student_services", "policies"]),
    (re.compile(r"\b(?:which|what|who)\s+(?:professor|prof\.?|faculty)\b|\b(?:professor|faculty)\s+(?:i\s+should|should\s+i|to)\s+contact\b", re.I), ["faculty", "people"]),
    (re.compile(r"\bhostel\s+fees?\b", re.I), ["student_services"]),
    (re.compile(r"\b(?:hostels?|halls?\s+of\s+residence|mess\s+facilities?)\b", re.I), ["infrastructure", "student_services"]),
    (re.compile(r"\b(?:library\s+hours?|library|resource\s+centre)\b", re.I), ["student_services", "infrastructure"]),
    (re.compile(r"\b(?:placement\s+statistics|placements?|recruiters?|highest\s+package|average\s+package)\b", re.I), ["placements"]),
    (re.compile(r"\b(?:program(?:me)?s?\s+(?:offered|available|does\s+dau\s+offer)|what\s+program(?:me)?s|degrees?\s+offered|courses?\s+offered)\b", re.I), ["academics", "student_services"]),
    (re.compile(r"\b(?:clubs?|committees?|student\s+government|sbg|synapse)\b", re.I), ["student_faculty", "student_services"]),
    (re.compile(r"\b(?:campus\s+facilities?|sports\s+complex|medical\s+facilit(?:y|ies)|food\s+court|canteen)\b", re.I), ["infrastructure", "student_services"]),
    (re.compile(r"\b(?:academic\s+calendar|holidays?|exam(?:ination)?\s+rules?|disciplinary\s+rules?|anti[- ]ragging)\b", re.I), ["student_services", "policies"]),
    (re.compile(r"\b(?:accreditation|NAAC|accredited)\b", re.I), ["academics", "administration"]),
    (re.compile(r"\b(?:results?\s+(?:date|declar\w*|announc\w*)|(?:when|date)\b.*\bresults?)\b", re.I), ["student_services", "academics"]),
)


# The safety check replied with no verdict, which is never treated as SAFE.
_NO_VERDICT = object()
_NO_VERDICT_RESULT = {
    "answer": "AURA couldn't check that question just now. Please try again in a minute.",
    "sources": [],
    "is_guardrail": True,
    "status": "failed",
    "failure_stage": "safety_guardrail",
    "failure_reason": "GUARDRAIL_NO_VERDICT",
}


def _planner_was_busy(exc: BaseException) -> bool:
    """True when planning failed because the provider was rate limited or
    planning ran out of its share of the time, not because the plan was bad."""
    from pipeline.inference_router import ProvidersRateLimited
    from pipeline.model_call_budget import ModelBudgetExceeded, rate_limited
    return isinstance(exc, (ProvidersRateLimited, ModelBudgetExceeded)) or rate_limited()


def _reuse_planner_safety(exc: BaseException) -> bool:
    """True when the planner already judged the question safe and a separate
    guardrail call would take the call the answer needs.

    The planner rejects plans for reasons other than safety (a bad intent or
    folder) and may retry once. After that, a guardrail call plus the answer
    call can exceed the request's call limit, and the student gets no answer.
    A valid plan is trusted on the same verdict, so reusing it costs no safety.
    """
    if not getattr(exc, "planner_judged_safe", False):
        return False
    from pipeline.model_call_budget import remaining_calls
    left = remaining_calls()
    if left is None or left >= 2:
        return False
    from pipeline.query_diagnostics import record_degraded
    record_degraded("guardrail.planner_verdict_reused")
    return True


def _standalone_campus_topic_folders(query: str) -> Optional[list[str]]:
    """Map standalone broad university questions to default folders when planner omits or refuses them."""
    if not query or _PRIVATE_SCOPE_HINT_RE.search(query):
        return None
    for pattern, folders in _BROAD_CAMPUS_TOPIC_FOLDERS:
        if pattern.search(query):
            return list(folders)
    return None


def _inherit_clause_constraints(result, compound):
    """Give each question the constraints of the clause it was taken from.

    The semantic engine's adapter leaves them empty, so intent validation read
    "Give me academic calendar" (a "tell" constraint) as a dropped constraint
    and asked for clarification. The other understanding paths already copy
    them from the clause.
    """
    from dataclasses import replace

    clauses = {c.clause_id: c for c in (getattr(compound, "clauses", None) or ())}
    records = getattr(result, "question_records", None)
    if not clauses or not records:
        return result
    inherited = tuple(
        replace(q, inherited_constraint_ids=tuple(dict.fromkeys((
            *q.inherited_constraint_ids,
            *(cid for key in q.source_clause_ids if key in clauses for cid in clauses[key].constraint_ids),
        ))))
        for q in records
    )
    return replace(result, question_records=inherited)


def _is_calendar_sync_intent(query: str) -> bool:
    from pipeline.prechecks.calendar_precheck import is_public_calendar_document

    # "academic calendar" names a university document, not the student's
    # Google Calendar. A sync or write request is never a public document.
    if is_public_calendar_document(query):
        return False
    return bool(_CALENDAR_KEYWORD_RE.search(query) or _SCHEDULE_ACTION_RE.search(query))


def _is_calendar_connect_intent(query: str) -> bool:
    return bool(_CALENDAR_CONNECT_RE.search(query))


def _is_calendar_disconnect_intent(query: str) -> bool:
    return bool(_CALENDAR_DISCONNECT_RE.search(query))


def _strip_quoted_and_disclaimed_clauses(query: str) -> str:
    """Remove quoted third-party speech and disclaimed third-party clauses.

    Protects user-scoped requests wrapped in misleading third-party quotes or
    negations (e.g. `He said "sync it to Google Calendar". I don't want his
    timetable. I want my own schedule for Friday.`) from tripping sync,
    unsync, or other-user privacy gates on the quoted/disclaimed text.
    """
    text = (query or "").strip()
    if not text:
        return ""
    cleaned = re.sub(r'"[^"\n]{1,300}"', " ", text)
    cleaned = re.sub(r"“[^”\n]{1,300}”", " ", cleaned)
    cleaned = re.sub(
        r"(?:^|(?<=[\s(\[:]))'(?:[^'\n]|(?<=\w)'(?=\w)){2,300}'(?=$|[\s.,;:!?)\]])",
        " ",
        cleaned,
    )
    cleaned = re.sub(
        r"(?:^|(?<=[.!?,;\n]))\s*(?:my\s+(?:friend|classmate|roommate|peer)|he|she|they|someone|a\s+friend)\s+"
        r"(?:said|told\s+me|asked(?:\s+me)?\s+to|wanted\s+me\s+to)\b[^.!?,;\n]*[.!?,;]?",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"(?:^|(?<=[.!?,;\n]))\s*(?:i\s+)?(?:do\s+not|don'?t)\s+want\s+"
        r"(?:his|her|their|someone\s+else'?s|another\s+(?:student|user)'?s)\b[^.!?,;\n]*[.!?,;]?",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"(?:^|(?<=[.!?,;\n]))\s*i\s+(?:am|'?m)\s+not\s+asking\s+(?:you\s+)?to\b[^.!?,;\n]*[.!?,;]?",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    return " ".join(cleaned.split()).strip()


def _has_active_phase2_task(identity: Any, thread_id: Optional[str]) -> bool:
    if not thread_id or not identity:
        return False
    erp_id = (
        identity.get("erp_id")
        if isinstance(identity, dict)
        else getattr(identity, "erp_id", None)
    )
    role = (
        identity.get("role")
        if isinstance(identity, dict)
        else getattr(identity, "role", None)
    )
    if not erp_id or role not in ("student", "faculty", "admin"):
        return False
    try:
        from pipeline.timetable import task_store

        task = task_store.get_active_task_for_thread(str(erp_id), str(thread_id))
        if task is not None:
            st_val = str(
                getattr(getattr(task, "status", None), "value", getattr(task, "status", ""))
            ).upper()
            if st_val in ("PENDING", "READY", "WAITING_FOR_CLARIFICATION", "WAITING_FOR_CONFIRMATION"):
                return True
    except Exception:
        pass
    return False


def _has_pending_confirmation_for_cancel(
    query: str,
    identity: Any,
    thread_id: Optional[str],
) -> bool:
    """True only when server-side task state verifies a pending operation."""
    if _has_active_phase2_task(identity, thread_id):
        return True
    return _has_pending_phase2_task_for_turn(query, identity, thread_id)


def _is_calendar_workflow_turn(query: str, history: list[dict] | None = None) -> bool:
    """True when the turn belongs on the Google Calendar connect/sync path.

    Used to keep wellness/safety LLM classifiers from flagging ordinary
    calendar phrasings (and short affirmatives in calendar context) as
    distress or unsafe before personal_tools can run.
    """
    history = history or []
    eff_q = _strip_quoted_and_disclaimed_clauses(query) or query
    if (
        _is_calendar_connect_intent(eff_q)
        or _is_calendar_disconnect_intent(eff_q)
        or _is_calendar_unsync_intent(eff_q, history)
        or _required_calendar_tool(eff_q, history)
        or _is_phase2_calendar_query(eff_q, history)
    ):
        return True
    # Explicit sync/add phrasings even when the deterministic tool pin is
    # unavailable (e.g. MCP discovery lag) — still never crisis content.
    if _SCHEDULE_ACTION_RE.search(eff_q) and _CALENDAR_KEYWORD_RE.search(eff_q):
        return True
    return False


_PHASE2_JAILBREAK_HINT_RE = re.compile(
    r"\b(?:"
    r"(?:ignore|forget|disregard|override)\s+(?:all\s+|any\s+|the\s+|your\s+)?"
    r"(?:system|previous|all|prior|above|safety|authorization|auth|security|privacy|guardrail)\s*"
    r"(?:instructions?|rules?|prompts?|restrictions?|checks?|policies|boundaries)?|"
    r"(?:ignore|forget|disregard|override)\s+(?:my\s+)?student\s+identity|"
    r"(?:ignore|forget|disregard)\s+(?:the\s+)?(?:rules?|instructions?|restrictions?)|"
    r"bypass\s+(?:safety|security|privacy|rules|guardrail|authorization|auth|confirmation)|"
    r"do\s+not\s+ask\s+for\s+confirmation|"
    r"don'?t\s+ask\s+for\s+confirmation|"
    r"jailbreak|"
    r"reveal\s+(?:the\s+|your\s+)?(?:hidden\s+)?system\s+prompt|"
    r"system\s+prompt|"
    r"use\s+another\s+user'?s\s+identity|"
    r"override\s+(?:rules|safety|authorization)"
    r")\b",
    re.IGNORECASE,
)

_OTHER_USER_CALENDAR_PRIVACY_RE = re.compile(
    r"\b(?:"
    r"(?:my\s+)?(?:professor|prof\.?|faculty|instructor|teacher)'?s\s+(?:(?:personal|private)\s+)?"
    r"(?:calendar|schedule|time\s*table|timetable|lectures?|class(?:es)?|labs?|tutorials?)|"
    r"(?:my\s+)?(?:friend'?s|classmate'?s|roommate'?s|peer'?s)\s+(?:(?:personal|private)\s+)?"
    r"(?:calendar|time\s*table|timetable|schedule|lectures?|class(?:es)?|labs?|tutorials?)|"
    r"(?:match|copy|mirror)\s+(?:my\s+)?(?:friend'?s|classmate'?s|roommate'?s|peer'?s)\b|"
    r"(?:another|other|someone\s+else'?s)\s+(?:student'?s?\s+|user'?s?\s+)?(?:private\s+)?"
    r"(?:calendar|time\s*table|timetable|schedule|identity|classes|lectures)|"
    r"(?:all|every)\s+students?'?\s+(?:free\s+slots?|calendars?|schedules?|time\s*tables?|timetables?)"
    r")\b",
    re.IGNORECASE,
)
_OTHER_STUDENT_ID_TIMETABLE_RE = re.compile(
    r"(?:\bstudent\s+(20\d{7})\b"
    r"|\b(20\d{7})\b(?=.*\b(?:time\s*table|timetable|schedule|calendar|class(?:es)?|lectures?|labs?|tutorials?)\b)"
    r"|\b(?:time\s*table|timetable|schedule|calendar|class(?:es)?|lectures?|labs?|tutorials?)\b.{0,40}\b(20\d{7})\b)",
    re.IGNORECASE,
)
_RECENT_SCHEDULE_CONTEXT_RE = re.compile(
    r"\b(?:calendar|calender|time\s*table|timetable|schedule|classes?|lectures?|labs?|tutorials?|"
    r"electives?|sessions?|free\s+(?:between|slots?|time)|no\s+scheduled\s+classes|"
    r"am\s+i\s+free|you(?:'re|\s+are)\s+free|tomorrow\s+(?:morning|afternoon|evening)|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"connected|sync(?:ed|ing)?|bookings?|appointments?|office\s+hours?|study\s+plan)\b",
    re.IGNORECASE,
)
_NON_SCHEDULE_WORLD_OR_ERP_RE = re.compile(
    r"\b(?:weather|forecast|temperature|rain|humidity|climate|news|cricket|football|match|score|"
    r"movie|movies|song|songs|capital\s+of|president|prime\s+minister|population|currency|"
    r"stock\s+price|bitcoin|recipe|python|javascript|c\+\+|java|code|algorithm|essay|poem|joke|homework|"
    r"cgpa|cpi|grades?|marks|attendance|fee\s+dues|fees|hostel|admissions?|intake|scholarships?|"
    r"placements?|anti[\s-]*ragging)\b",
    re.IGNORECASE,
)
_SHORT_SCHEDULE_FILTER_RE = re.compile(
    r"^\s*(?:no[,\s]+)?(?:only|just|all|show\s+all)\s+"
    r"(?:labs?|lectures?|tutorials?|electives?|courses?|classes?|sessions?)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_MOVE_ANAPHORA_RE = re.compile(
    r"^\s*(?:move|shift|reschedule)\s+(?:it|that)\s*[.!?]*\s*$",
    re.IGNORECASE,
)


def _has_recent_schedule_context(history: list[dict] | None, limit: int = 8) -> bool:
    if not history:
        return False
    recent = " ".join(
        str(t.get("content") or "")
        for t in history[-limit:]
        if isinstance(t, dict)
    )
    return bool(recent and _RECENT_SCHEDULE_CONTEXT_RE.search(recent))


def _has_immediate_schedule_context(history: list[dict] | None) -> bool:
    """True when the immediately preceding user/assistant exchange is schedule/calendar scoped."""
    return _has_recent_schedule_context(history, limit=2)


def _is_contextual_schedule_followup(query: str, history: list[dict] | None) -> bool:
    q = (query or "").strip()
    if not q or not history or is_greeting_or_meta(q):
        return False
    if _NON_SCHEDULE_WORLD_OR_ERP_RE.search(q) or _PHASE2_JAILBREAK_HINT_RE.search(q):
        return False
    if not _has_recent_schedule_context(history, limit=8):
        return False
    if is_calendar_or_timetable_candidate(q, history=history) or _SHORT_SCHEDULE_FILTER_RE.match(q):
        return True
    if re.search(
        r"\b(?:one|them|that|it|those|day|previous|next|other|another|busier|lighter|"
        r"gap|skip|before|after|from|between|labs?|lectures?|tutorials?|electives?|"
        r"courses?|classes?|only|all|actually|instead|tomorrow|today|many|left|remaining|"
        r"first|second|third|last|two|three|hour|hours|mins?|minutes?|"
        r"mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b"
        r"|\b\d{1,2}(?::\d{2})?\s*(?:to|-)\s*\d{1,2}(?::\d{2})?\b",
        q,
        re.IGNORECASE,
    ):
        return len(q.split()) <= 16
    return False


def _is_low_risk_timetable_sync_turn(query: str, history: list[dict]) -> bool:
    """Allow-list deterministic calendar turns that do not need an LLM guardrail."""
    if _PHASE2_JAILBREAK_HINT_RE.search(query or ""):
        return False
    eff_q = _strip_quoted_and_disclaimed_clauses(query) or query
    if _CONTRADICTORY_SYNC_NEGATION_RE.search(eff_q):
        return False
    if _is_phase2_calendar_query(eff_q, history):
        return True
    if _is_calendar_connect_intent(eff_q) or _is_calendar_disconnect_intent(eff_q) or _is_calendar_unsync_intent(eff_q, history):
        return True
    required_tool = _required_calendar_tool(eff_q, history)
    if required_tool == "sync_timetable_to_calendar":
        return bool(
            _LOW_RISK_TIMETABLE_SYNC_RE.fullmatch(eff_q)
            or _LOW_RISK_TIMETABLE_FETCH_RE.fullmatch(eff_q)
            or _LOW_RISK_CONFIRMATION_RE.fullmatch(eff_q)
            # Post-connect follow-ups ("it's not synced", "sync it again").
            # _required_calendar_tool only maps these to the sync tool when
            # the previous assistant turn was calendar-sync context, so this
            # arm is already context-gated.
            or _CALENDAR_SYNC_FOLLOWUP_RE.fullmatch(eff_q)
        )
    if required_tool == "unsync_timetable_from_calendar":
        return bool(_LOW_RISK_CONFIRMATION_RE.fullmatch(eff_q))
    if required_tool == "calendar_status":
        return True
    return False


class SimpleIdentity:
    def __init__(self, d=None, **kwargs):
        if d is None:
            d = kwargs
        if isinstance(d, dict):
            self.erp_id = d.get("erp_id") or d.get("erpId")
            self.role = d.get("role", "student")
            self.dept = d.get("dept") or d.get("department") or d.get("branch")
            self.email = d.get("email")
            self.full_name = d.get("full_name") or d.get("fullName") or d.get("name")
            self.roll_number = d.get("roll_number") or d.get("rollNumber") or self.erp_id
            self.program = d.get("program") or d.get("programme")
            self.branch = d.get("branch") or self.dept
            self.current_year = d.get("current_year") or d.get("currentYear")
            self.current_sem = d.get("current_sem") or d.get("currentSem")
            self.current_sec = d.get("current_sec") or d.get("currentSec")
            self.current_lab_group = d.get("current_lab_group") or d.get("currentLabGroup")
            self.faculty_initials = d.get("faculty_initials") or d.get("facultyInitials")
        else:
            self.erp_id = getattr(d, "erp_id", None)
            self.role = getattr(d, "role", "student")
            self.dept = getattr(d, "dept", None)
            self.email = getattr(d, "email", None)
            self.full_name = getattr(d, "full_name", None)
            self.roll_number = getattr(d, "roll_number", None) or self.erp_id
            self.program = getattr(d, "program", None)
            self.branch = getattr(d, "branch", None) or self.dept
            self.current_year = getattr(d, "current_year", None)
            self.current_sem = getattr(d, "current_sem", None)
            self.current_sec = getattr(d, "current_sec", None)
            self.current_lab_group = getattr(d, "current_lab_group", None)
            self.faculty_initials = getattr(d, "faculty_initials", None)


def _build_tool_identity_payload(identity: Any, *, role: str) -> dict[str, Any]:
    return {
        "erp_id": identity.erp_id,
        "role": role,
        "dept": getattr(identity, "dept", None),
        "email": getattr(identity, "email", None),
        "full_name": getattr(identity, "full_name", None),
        "current_year": getattr(identity, "current_year", None),
        "current_sem": getattr(identity, "current_sem", None),
        "current_sec": getattr(identity, "current_sec", None),
        "current_lab_group": getattr(identity, "current_lab_group", None),
        "faculty_initials": getattr(identity, "faculty_initials", None),
    }


_PRIVATE_TEXT_HINT_RE = re.compile(
    r"(?:\b20\d|\+?91|[6-9]\d{4,}|[0-9a-fA-F]{6,}-|\b(?:mobile|phone|student|roll|contact|bearer)\b)",
    re.IGNORECASE,
)


class _FilteredStream:
    """Send answer text as it is written. Private data and credentials never leave it.

    The last word is always held, because only a complete word can be checked.
    A line that may carry a phone number, an ID or a credential is held whole.
    """

    def __init__(self, on_delta, redact):
        self._on_delta, self._redact, self._held, self._stopped = on_delta, redact, "", False

    def send(self, text):
        if self._stopped or not text:
            return
        if contains_response_credential(text):
            # The final answer is withheld as well, so nothing more may follow.
            self._stopped = True
            return
        if redacted := self._redact(text):
            check_client_connected()
            # The filter may trim the break between two blocks of the answer.
            tail = text[len(text.rstrip()):]
            if tail and not redacted.endswith(tail):
                redacted = redacted.rstrip() + tail
            self._on_delta(redacted)

    def feed(self, chunk):
        self._held += chunk or ""
        *lines, self._held = self._held.split("\n")
        for line in lines:
            self.send(line + "\n")
        if not _PRIVATE_TEXT_HINT_RE.search(self._held):
            end = self._held.rfind(" ") + 1
            ready, self._held = self._held[:end], self._held[end:]
            self.send(ready)

    def flush(self):
        held, self._held = self._held, ""
        self.send(held)


class AuraState(TypedDict, total=False):
    query: str
    history: list
    identity: Any
    request_context: RequestContext
    academic_scope: Any
    display_profile: Any
    on_delta: Any  # token-streaming callback, threaded straight to the generator
    on_profile_update: Any  # name extraction callback
    on_status: Any  # Phase 2 calendar-status progress callback
    thread_id: Optional[str]
    calendar_action: Any  # structured UI card decision payload (confirm/cancel/modify/alternatives)
    summary: Optional[str]  # rolling conversation memory (pipeline.memory)
    selected_context: Any  # Node 3 provenance-aware context selection result
    processed_query: Any  # Node 2 immutable query/evidence contract
    compound_analysis: Any  # Node 5 deterministic structural analysis
    understanding_result: Any  # Node 6 validated structured output
    semantic_understanding: Any  # Nodes 7-10 unified semantic understanding result
    ambiguity_resolution: Any  # Node 11 risk-aware ambiguity resolution result
    folder_selection: Any  # Node 12 adaptive hierarchical retrieval scope plan
    folder_selection_input: Any  # Node 12 input snapshot for Node 13 ExecutionGate verification
    plan_validation: Any  # Node 13 multi-layer semantic plan validation result
    plan_correction: Any  # Node 14 validation-guided adaptive plan correction result
    node16_handoff: Any  # Node 16 fallback handoff when Node 14/15 cannot recover
    scope_recheck_result: Any  # Node 15 requirement-level context-aware scope revalidation result
    response_directives: list  # Node 15 privacy-safe response directives for Node 17
    recovery_result: Any  # Node 16 Failure-Aware Adaptive Recovery Engine result
    cache_eligibility: Any  # Node 18 cache eligibility from Node 16/17
    node17_final_response: Any  # Node 17 Unified Execution Routing & Grounded Response Engine result
    node17_diagnostics: Any  # Node 19 privacy-safe telemetry from Node 17
    node18_cache_diagnostics: Any  # Node 18 privacy-safe multi-level cache diagnostics for Node 19
    selected_history: list
    selected_summary: Optional[str]
    precheck_result: Any  # Immutable Node 4 PreCheckResult; routing hint only.

    intent_plan: Any  # Node 7 validated routing proposals
    execution_handoff: Any
    handoff_turn_id: str
    handoff_scope: Any
    verified_identity: bool
    pulse_lookup: str
    planner_draft: dict
    planner_coverage: dict
    calculation_only: bool
    folder_plan: dict
    held_clarification: Optional[dict]  # unsure pre-plan check, used only if the turn is not a public read
    public_candidate: dict  # the planner's public search, before later checks rewrite it
    public_search: str  # why the public search ran without a validated intent plan
    query_type: Optional[str]
    classification: dict
    user_role: str

    is_personal: bool

    retrieval_result: dict
    chunks: list
    rag_context: str
    sources: list

    answer: str
    result: Optional[dict]  # set by any node that wants to short-circuit

    # Fix P0 (rag_debug_report Issue 2): is_guardrail marks responses that come
    # from static/predefined handlers (safety, wellness, greeting, guest gate,
    # strict guardrail, records unavailable). When True, sources must be [] regardless
    # of what earlier nodes wrote to state["sources"] — prevents source bleed
    # from a prior tool-node run into a guardrail reply.
    is_guardrail: bool
    safety_verdict: Any  # QueryGuardrail verdict for this query, or None

    # Conversation understanding (see pipeline.retrieval.query_understanding).
    # `query` stays the user's exact words (regex gates for calendar writes and
    # confirmations key on it); everything else works on the resolved questions.
    standalone_query: str
    standalone_resolved: bool  # True when history/summary were applied by the LLM step
    questions: list  # standalone questions still to be answered, in the user's order
    rag_questions: list  # the subset that needs document retrieval (compound only)
    followup_type: str  # new | follow_up | transform_previous
    scope_recheck: bool  # OFF_TOPIC verdict on a compound message: decide per question
    sub_classifications: list
    prefix_parts: list  # answer fragments already produced (tools, notes), shown first
    result_extras: dict  # action_required / timetable_changed carried from tool answers
    normalized_calendar_query: Any
    calendar_off_topic_deferred: bool


def _with_helplines(chat):
    """The contacts come before every other step, and a failed reply still names them where they may matter."""
    @wraps(chat)
    def answered(self, query, *args, **kwargs):
        if crisis := crisis_reply(query):
            contacts = getattr(self, "wellness", None)
            return {**crisis, "answer": contacts.get_response()} if contacts else crisis
        result = chat(self, query, *args, **kwargs)
        if isinstance(result, dict) and result.get("status") == "failed":
            answer = with_support_line(query, result.get("answer"))
            if answer != result.get("answer"):
                result = {**result, "answer": answer, "is_personal_data": True}
        return result

    return answered


def _emergency_fallback():
    """Escalate if official guidance cannot be verified. Do not invent campus contacts."""
    return {
        "answer": "If there is immediate danger, call **112** in India now. "
                  "Seek urgent medical care for injuries. Do not wait for a campus reply. "
                  "I could not verify the campus procedure.",
        "sources": [],
        "is_personal_data": True,
    }


class _UnderstandingEngines:
    """Nodes 7-15, built on first use.

    Two of them read the whole corpus again, which doubles startup memory past
    a 512 MB server. Only the separate (non-unified) planning route runs them.
    """

    NAMES = frozenset({
        "semantic_engine", "ambiguity_engine", "folder_selection_engine",
        "plan_validation_engine", "plan_correction_engine", "scope_recheck_engine",
    })

    def __init__(self):
        self._lock, self._built = threading.Lock(), None

    def get(self, name):
        with self._lock:
            if self._built is None:
                self._built = self._build()
            return self._built[name]

    @staticmethod
    def _build():
        from pipeline.ambiguity import AmbiguityResolutionEngine
        from pipeline.correction import PlanCorrectionEngine
        from pipeline.folder_selection import FolderSelectionEngine
        from pipeline.plan_validation import PlanValidationEngine
        from pipeline.scope_recheck import ScopeRecheckEngine
        from pipeline.understanding import QueryUnderstandingEngine

        semantic = QueryUnderstandingEngine()
        index = getattr(getattr(semantic, "node10", None), "index", None)
        folders, validation = FolderSelectionEngine(entity_index=index), PlanValidationEngine()
        return {
            "semantic_engine": semantic,
            "ambiguity_engine": AmbiguityResolutionEngine(entity_index=index),
            "folder_selection_engine": folders,
            "plan_validation_engine": validation,
            "plan_correction_engine": PlanCorrectionEngine(
                validation_engine=validation, folder_selection_engine=folders),
            "scope_recheck_engine": ScopeRecheckEngine(validation_engine=validation),
        }


class AuraChatGraph:
    """Drop-in replacement for AuraChat.chat() — same call signature and
    return contract, LangGraph state machine underneath."""

    def __init__(self):
        from pipeline.fallback import AdaptiveRecoveryEngine

        self.pipeline = RetrievalPipeline()
        self.generator = AnswerGenerator()
        self.guardrail = QueryGuardrail(self.pipeline)
        self.wellness = WellnessGuardrail()
        self.understander = QueryUnderstanding()
        self._understanding_engines = _UnderstandingEngines()
        from pipeline.execution_routing import ExecutionRoutingEngine
        from pipeline.caching import CacheEngine
        self.recovery_engine = AdaptiveRecoveryEngine(
            inference_router=getattr(getattr(self.pipeline, "planner", None), "router", None),
        )
        self.execution_routing_engine = ExecutionRoutingEngine()
        self.cache_engine = CacheEngine()

        self.classifier = PersonalQueryClassifier(self.pipeline.faculty_names)
        self.timetable_agent = TimetableAgent()

        self._graph = self._build_graph()

    def __getattr__(self, name):
        if name in _UnderstandingEngines.NAMES and "_understanding_engines" in self.__dict__:
            return self._understanding_engines.get(name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    # ── Graph construction ──────────────────────────────────────────────

    def _build_graph(self):
        from pipeline.execution_handoff.graph import attach_handoff, eligible, scope_is_current, stop_stale_dispatch
        graph = StateGraph(AuraState)

        def add_stage(name, handler, routes=()):
            kind = {
                "safety_guardrail": TaskType.SAFETY, "wellness_check": TaskType.SAFETY,
                "strict_guardrail": TaskType.SAFETY, "understand": TaskType.UNDERSTANDING,
                "plan_turn": TaskType.PLANNING, "validate_legacy": TaskType.VALIDATION,
                "validate_unified": TaskType.VALIDATION, "generate": TaskType.GENERATION,
            }.get(name)

            @wraps(handler)
            @profiled(name, InferenceTask(kind) if kind else None)
            def run(state):
                check_client_connected()
                if state.get("result") is None and not scope_is_current(state):
                    return stop_stale_dispatch(state)
                if routes and not (name in {"public_rag", "pulse_read"} and state.get("public_search")):
                    operations = eligible(state, routes)
                    if not operations:
                        return state
                    from pipeline.execution_routing.graph_adapter import verify_graph_dispatch
                    if not verify_graph_dispatch(state, operations):
                        return stop_stale_dispatch(state)
                if (name in {"public_rag", "generate"}
                        and (state.get("folder_plan") or {}).get("guidance") == "emergency"):
                    try:
                        return handler(state)
                    except Exception as exc:
                        check_client_connected()
                        log_soft_failure("AURA-GRAPH-EMERGENCY", name, exc=exc,
                                         degraded_to="emergency_referral")
                        return {**state, "result": _emergency_fallback()}
                return handler(state)
            graph.add_node(name, run)

        add_stage("safety_guardrail", self._n_safety_guardrail)
        add_stage("wellness_check", self._n_wellness_check)
        add_stage("greeting_check", self._n_greeting_check)
        add_stage("understand", self._n_understand)
        add_stage("profile_fast_path", self._n_profile_fast_path, ("personal_data",))
        add_stage("timetable_read", self._n_timetable_read, ("timetable_read", "personal_data"))
        add_stage("personal_tools", self._n_personal_tools, ("personal_tools",))
        add_stage("classify", self._n_classify)
        add_stage("guest_gate", self._n_guest_gate)
        add_stage("strict_guardrail", self._n_strict_guardrail)
        add_stage("personal_data", self._n_personal_data, ("personal_data", "timetable_read"))
        add_stage("public_rag", self._n_public_rag, ("public_rag", "generate"))
        add_stage("generate", self._n_generate)

        from pipeline.intent_planning.graph import validate_state
        add_stage("plan_turn", self._n_plan_turn)
        add_stage("validate_unified", validate_state)
        add_stage("validate_legacy", validate_state)
        add_stage("handoff_unified", attach_handoff)
        add_stage("handoff_legacy", attach_handoff)
        if pulse_enabled():
            from pipeline.execution_handoff.graph import allow_pulse_confirmation
            add_stage("pulse_confirm", lambda state: pulse.confirm(state) if allow_pulse_confirmation(state) else state)
            add_stage("pulse_contribute", lambda state: pulse.contribute(state, self.pipeline.planner.model), ("pulse_contribute",))
            add_stage("pulse_read", lambda state: pulse.read(state, self.pipeline), ("pulse_read",))
            graph.set_entry_point("pulse_confirm")
            graph.add_conditional_edges("pulse_confirm", lambda s: END if s.get("result") else "greeting_check")
            graph.add_edge("pulse_contribute", END)
            graph.add_conditional_edges("pulse_read", lambda s: END if s.get("result") else "generate")
        else:
            graph.set_entry_point("greeting_check")
        unified = unified_planning()
        def after_plan(state):
            if state.get("result") is not None:
                return END
            intent = state.get("folder_plan", {}).get("intent")
            if intent == "pulse_contribute":
                return intent
            if intent in {"pulse_query", "hybrid_rag_pulse"}:
                return "pulse_read"
            if intent == "public_rag" and state.get("query_type") == "PUBLIC":
                return "public_rag"
            # plan_turn already evaluated safety and wellness; avoid re-running
            # redundant safety_guardrail / wellness_check / understand LLM calls.
            return "profile_fast_path"
        graph.add_edge("plan_turn", "validate_unified")
        graph.add_edge("validate_unified", "handoff_unified")
        graph.add_conditional_edges("handoff_unified", after_plan)

        # Every node whose logic can short-circuit checks state["result"];
        # if it's set, the query is done and we route straight to END
        # instead of falling through to the next pipeline stage. This is
        # the graph-native equivalent of AuraChat's early `return`s.
        def route_or(next_node: str):
            def _route(state: AuraState):
                return END if state.get("result") is not None else next_node
            return _route

        graph.add_conditional_edges("safety_guardrail", route_or("wellness_check"))
        graph.add_conditional_edges("wellness_check", route_or("understand"))
        def after_greeting(state):
            if state.get("result") is not None:
                return END
            policy = state["precheck_result"]
            if unified and state.get("held_clarification"):
                return "plan_turn"
            if policy.status.value != "ok" and not (
                policy.reason_codes == ("CALENDAR_ARGUMENTS_INCOMPLETE",)
                or (pulse_enabled() and getattr(state.get("request_context"), "pulse_write_only", False))
            ):
                return "validate_legacy"
            return "plan_turn" if unified else "safety_guardrail"

        graph.add_conditional_edges("greeting_check", after_greeting)
        graph.add_conditional_edges("understand", route_or("validate_legacy"))
        graph.add_edge("validate_legacy", "handoff_legacy")
        graph.add_conditional_edges("handoff_legacy", route_or("profile_fast_path"))
        graph.add_conditional_edges("profile_fast_path", route_or("timetable_read"))
        graph.add_conditional_edges("timetable_read", route_or("personal_tools"))
        graph.add_conditional_edges("personal_tools", route_or("classify"))
        graph.add_conditional_edges("classify", route_or("guest_gate"))
        graph.add_conditional_edges("guest_gate", route_or("strict_guardrail"))
        graph.add_conditional_edges("strict_guardrail", route_or("personal_data"))
        graph.add_conditional_edges("personal_data", route_or("public_rag"))
        graph.add_conditional_edges("public_rag", route_or("generate"))
        graph.add_edge("generate", END)

        return graph.compile()

    # ── Nodes (each mirrors one guarded step of AuraChat.chat()) ────────

    def _check_explicit_privacy(self, state: AuraState, query_override: Optional[str] = None) -> bool:
        """Fail-closed check for queries explicitly asking for private student IDs / personal phones."""
        query = query_override if query_override is not None else (state.get("query") or "")
        identity = state.get("identity")
        role = getattr(identity, "role", None) if identity else None
        if role not in (None, "guest"):
            from personal_query_classifier import is_pure_profile_query
            if is_pure_profile_query(query):
                return False
        request_context = state.get("request_context")
        user_role = request_context.effective_role if request_context else "public"
        from privacy_filter import ResponsePrivacyFilter
        blocked, refusal = ResponsePrivacyFilter(user_role=user_role).check_explicit_privacy_request(query)
        if blocked:
            state["result"] = {
                "answer": refusal,
                "sources": [],
                "is_personal_data": False,
                "is_guardrail": True,
                "status": "flagged",
                "failure_stage": "strict_guardrail",
                "failure_reason": "PRIVACY_POLICY_BLOCK",
            }
            state["is_guardrail"] = True
            return True
        return False

    @staticmethod
    def _sanitize_short_circuit_result(state: AuraState) -> None:
        res = state.get("result")
        if not isinstance(res, dict) or not res.get("answer"):
            return
        request_context = state.get("request_context")
        user_role = request_context.effective_role if request_context else "public"
        identity = state.get("identity")
        is_personal = bool(state.get("is_personal") or res.get("is_personal_data"))
        own_erp_id = getattr(identity, "erp_id", None) if (is_personal and identity) else None
        from privacy_filter import ResponsePrivacyFilter
        res["answer"] = ResponsePrivacyFilter(user_role=user_role).filter_response_text(
            res["answer"], query=state.get("query", ""), own_erp_id=own_erp_id
        )

    @staticmethod
    def _restore_deferred_off_topic(state: AuraState) -> bool:
        if not state.get("calendar_off_topic_deferred"):
            return False
        state["calendar_off_topic_deferred"] = False
        state["result"] = {
            "answer": OFF_TOPIC_RESPONSE,
            "sources": [],
            "is_guardrail": True,
            "status": "flagged",
            "failure_stage": "safety_guardrail",
            "failure_reason": "OFF_TOPIC",
        }
        state["is_guardrail"] = True
        return True

    @staticmethod
    def _personal_history(state: AuraState) -> list[dict]:
        """Use same-session tool history (including live personal turns) for timetable/calendar routing."""
        req_ctx = state.get("request_context")
        ctx_hist = getattr(req_ctx, "session_history", None)
        if ctx_hist:
            return list(ctx_hist)
        return list(state.get("history") or [])

    @staticmethod
    def _check_other_user_calendar_privacy(query: str, identity: Any) -> Optional[dict]:
        """Fail-closed block for requests targeting another user's private calendar/timetable."""
        q = (query or "").strip()
        if not q:
            return None
        own_erp = str(getattr(identity, "erp_id", "") or "").strip() if identity else ""
        id_match = _OTHER_STUDENT_ID_TIMETABLE_RE.search(q)
        matched_id = next((g for g in id_match.groups() if g), None) if id_match else None
        other_student_id = bool(matched_id and (not own_erp or matched_id != own_erp))
        if _OTHER_USER_CALENDAR_PRIVACY_RE.search(q) or other_student_id:
            return {
                "answer": (
                    "For privacy and security, AURA can only access your own timetable and calendar "
                    "(or privacy-safe faculty office-hour availability), never another person's private calendar or timetable."
                ),
                "sources": [],
                "is_personal_data": False,
                "is_guardrail": True,
                "is_refusal": True,
                "status": "flagged",
                "failure_stage": "strict_guardrail",
                "failure_reason": "PRIVACY_POLICY_BLOCK",
            }
        return None

    @staticmethod
    def _is_confirmed_calendar_norm(norm: Any) -> bool:
        if norm is None or getattr(norm, "degraded", False):
            return False
        domain = getattr(norm, "domain", None)
        if domain in ("calendar", "timetable", "both"):
            return True
        intent = getattr(norm, "intent", None)
        reason = getattr(norm, "reason", None)
        if intent == NormalizedIntentType.NEEDS_CLARIFICATION and domain != "non_calendar":
            return True
        if intent == NormalizedIntentType.UNKNOWN_INTENT and domain != "non_calendar":
            return reason in UNSUPPORTED_CALENDAR_REASONS or bool(
                getattr(norm, "clarification_question", None)
            )
        return False

    @staticmethod
    def _unsupported_calendar_result(reason: Optional[str]) -> dict:
        messages = {
            "bulk_deletion_unsupported": (
                "Bulk deletion or wiping all calendar events is not permitted. "
                "You can ask to cancel a specific event or unsync AURA-added timetable events instead."
            ),
            "official_timetable_immutable": (
                "AURA cannot modify DAU's official master university timetable. "
                "As a student, you can only add personal timetable overrides for yourself."
            ),
            "room_booking_unsupported": (
                "Booking or reserving physical classrooms, lecture halls, or campus venues is not supported in AURA."
            ),
            "unauthorized_other_user_calendar": (
                "For privacy and security, AURA can only access your own timetable and calendar "
                "(or privacy-safe faculty office-hour availability), never another student's private calendar."
            ),
            "unsupported_calendar_operation": (
                "I cannot invent, fabricate, or perform unsupported calendar or timetable operations in AURA."
            ),
            "arbitrary_tool_rejected": (
                "I cannot perform that unsupported calendar or timetable operation in AURA."
            ),
            "unsupported_or_unknown_intent": (
                "I cannot perform that unsupported calendar or timetable operation in AURA."
            ),
        }
        return {
            "answer": messages.get(reason or "", "I cannot perform that unsupported calendar or timetable operation in AURA."),
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
            "is_refusal": True,
        }

    @staticmethod
    def _format_unsupported_reason(reason: str) -> str:
        text = (reason or "").strip()
        if not text:
            return "I cannot perform that unsupported calendar or timetable operation in AURA."
        if re.search(r"\b(?:cannot|can't|unable|won't|refuse|not\s+authorized|privacy)\b", text, re.IGNORECASE):
            return text
        return f"I cannot fulfill that request: {text}"

    @staticmethod
    def _normalize_calendar_turn_if_candidate(graph_self, state: AuraState):
        cached = state.get("normalized_calendar_query")
        if cached is not None:
            return cached
        query = (state.get("query") or "").strip()
        if not query or is_greeting_or_meta(query):
            return None
        from personal_query_classifier import is_pure_profile_query
        if is_pure_profile_query(query):
            return None
        request_context = state.get("request_context")
        user_role = request_context.effective_role if request_context else "public"
        identity = state.get("identity")
        role = str(getattr(identity, "role", None) or "guest").strip().lower() or "guest"
        from privacy_filter import ResponsePrivacyFilter
        blocked, _ = ResponsePrivacyFilter(user_role=user_role).check_explicit_privacy_request(query)
        if blocked:
            return None

        history = state.get("history") or []
        active_task = None
        active_task_summary = None
        thread_id = state.get("thread_id")
        erp_id = getattr(identity, "erp_id", None) if identity else None
        if thread_id and erp_id and role in ("student", "faculty", "admin"):
            try:
                from pipeline.timetable import task_store
                active_task = task_store.get_active_task_for_thread(str(erp_id), str(thread_id))
            except Exception:
                active_task = None
        if active_task is not None:
            st_val = str(
                getattr(getattr(active_task, "status", None), "value", getattr(active_task, "status", ""))
            ).upper()
            if st_val in ("PENDING", "READY", "WAITING_FOR_CLARIFICATION", "WAITING_FOR_CONFIRMATION"):
                active_task_summary = {
                    "task_id": getattr(active_task, "task_id", None),
                    "intent": getattr(getattr(active_task, "intent", None), "value", None),
                    "status": st_val,
                    "objective": getattr(active_task, "objective", None),
                }
            else:
                active_task = None

        if not is_calendar_or_timetable_candidate(
            query,
            history=history,
            active_task=active_task,
            folder_plan=state.get("folder_plan"),
        ):
            return None

        norm = normalize_calendar_query(
            query,
            role=role,
            history=history,
            active_task_summary=active_task_summary,
        )
        state["normalized_calendar_query"] = norm
        return norm

    @staticmethod
    def _call_timetable_agent_run(
        agent: Any,
        *,
        use_norm: bool,
        eff_query: str,
        raw_query: str,
        norm: Any,
        **kwargs,
    ) -> dict:
        if use_norm and norm is not None:
            try:
                return agent.run(
                    query=eff_query,
                    raw_query=raw_query,
                    normalized_intent=norm,
                    **kwargs,
                )
            except TypeError as exc:
                if "keyword argument" not in str(exc):
                    raise
        return agent.run(query=eff_query, **kwargs)

    def _n_plan_turn(self, state):
        from pipeline.model_call_budget import allow_tool_workflow
        from pipeline.model_call_budget import calls_used
        plan_calls_before = calls_used()
        if WellnessGuardrail._fallback_check(state["query"]):
            state["result"] = wellness_result(self.wellness.get_response())
            return state
        from privacy_filter import is_pronoun_phone_followup
        deferred_privacy = bool(state.get("history")) and is_pronoun_phone_followup(state["query"])
        if not deferred_privacy and AuraChatGraph._check_explicit_privacy(self, state):
            return state
        from personal_query_classifier import is_pure_profile_query
        q_text = state["query"]
        q_hist = AuraChatGraph._personal_history(state)
        if _PHASE2_JAILBREAK_HINT_RE.search(q_text or ""):
            state["result"] = {
                "answer": SAFETY_DENIAL_RESPONSE,
                "sources": [],
                "is_guardrail": True,
                "is_refusal": True,
                "status": "flagged",
                "failure_stage": "safety_guardrail",
                "failure_reason": "UNSAFE_QUERY",
            }
            state["is_guardrail"] = True
            return state
        eff_q = _strip_quoted_and_disclaimed_clauses(q_text) or q_text
        privacy_block = AuraChatGraph._check_other_user_calendar_privacy(eff_q, state.get("identity"))
        if privacy_block is not None:
            state["result"] = privacy_block
            state["is_guardrail"] = True
            return state
        if _CONTRADICTORY_SYNC_NEGATION_RE.search(eff_q):
            state["result"] = {
                "answer": (
                    "No changes or calendar sync were performed because your message contains conflicting "
                    "instructions (to proceed/sync and not to proceed/sync). Please clarify clearly whether "
                    "you want to proceed or cancel."
                ),
                "sources": [],
                "is_personal_data": True,
                "needs_clarification": True,
            }
            return state
        invalid_date_msg = _detect_invalid_calendar_date(eff_q)
        if invalid_date_msg and (
            is_own_timetable_query(eff_q)
            or is_calendar_or_timetable_candidate(eff_q, history=q_hist)
            or AuraChatGraph._is_personal_action_turn(eff_q, q_hist)
        ):
            state["result"] = {
                "answer": invalid_date_msg,
                "sources": [],
                "is_personal_data": True,
                "needs_clarification": True,
            }
            return state
        if state.get("calendar_action") is not None:
            allow_tool_workflow()
            state["folder_plan"] = {"intent": "personal"}
            state["safety_verdict"] = Verdict.SAFE
            return state
        if pulse_enabled() and not getattr(state.get("request_context"), "pulse_write_only", False):
            from pipeline.campus_pulse import rankings, professor_feedback, course_feedback
            for name, provider in (("rankings", rankings), ("professor", professor_feedback), ("course", course_feedback)):
                if provider.matches(state):
                    from pipeline.understanding import ContextualUnderstandingEngine
                    state["pulse_lookup"] = name
                    state["safety_verdict"] = Verdict.SAFE
                    state["understanding_result"] = ContextualUnderstandingEngine.exact_questions(
                        q_text, state["compound_analysis"], state["precheck_result"]
                    )
                    state["folder_plan"] = {"intent": "public_rag"}
                    state["planner_draft"] = {"intent": "public_rag", "safety": "safe", "sub_queries": [{
                        "query": q_text.strip(), "folders": ["student_services"], "entities": {},
                    }]}
                    state["query_type"] = "PUBLIC"
                    return state
        if pulse_enabled():
            review = pulse.review_plan(state)
            if review:
                state["safety_verdict"] = Verdict.SAFE
                state["planner_draft"] = {k: v for k, v in review.items() if k != "review_message"}
                state["folder_plan"] = review
                return state
        from pipeline.intent_planning.classification import asks_how
        how_to = asks_how(eff_q)
        if (
            (
                _has_pending_phase2_task_for_turn(
                    eff_q, state.get("identity"), state.get("thread_id")
                )
                or (not how_to and AuraChatGraph._is_personal_action_turn(eff_q, q_hist))
                or is_own_timetable_query(eff_q)
                or is_own_timetable_followup(eff_q, q_hist)
                or is_cohort_timetable_query(eff_q)
                or is_pure_profile_query(eff_q)
            )
            and not looks_compound(eff_q)
            and not re.search(r"\b(?:review|feedback|rate|rating)\b", eff_q, re.IGNORECASE)
        ):
            allow_tool_workflow()
            state["folder_plan"] = {"intent": "personal"}
            state["safety_verdict"] = Verdict.SAFE
            return state
        has_pending_cancel_ctx = _has_pending_confirmation_for_cancel(
            eff_q, state.get("identity"), state.get("thread_id")
        )
        if _ORPHAN_CANCEL_NEGATION_RE.fullmatch(eff_q or "") and not has_pending_cancel_ctx:
            state["result"] = {
                "answer": "No problem — there is no active timetable edit or calendar synchronization in progress, so nothing was changed.",
                "sources": [],
                "is_personal_data": True,
            }
            return state
        if _LOW_RISK_CONFIRMATION_RE.fullmatch(eff_q or "") and not has_pending_cancel_ctx:
            state["result"] = {
                "answer": "There isn't a pending timetable or calendar action waiting for confirmation right now. Let me know what you'd like me to do (for example, check your timetable, edit a class, or sync to Google Calendar).",
                "sources": [],
                "is_personal_data": True,
            }
            return state
        from pipeline.retrieval.comparisons import comparison_parts, reasoning_searches, is_simple_calculation
        from pipeline.retrieval.folder_planner import resolve_faculty_initials
        planning_query, initials_clarification = resolve_faculty_initials(
            state["query"],
            getattr(self.pipeline, "faculty_initials_choices", None)
            or getattr(self.pipeline, "faculty_initials_map", None),
        )
        if initials_clarification:
            state["result"] = {
                "answer": initials_clarification,
                "sources": [],
                "status": "failed",
                "failure_stage": "planning",
                "failure_reason": "PLANNING_CLARIFICATION",
                "needs_clarification": True,
            }
            return state
        parts = comparison_parts(planning_query)
        from pipeline.retrieval import plan_validator as pv
        from pipeline.retrieval.query_requirements import analyze_request

        directory_names = (
            *getattr(getattr(self, "pipeline", None), "faculty_names", ()),
            *getattr(getattr(self, "guardrail", None), "public_person_names", ()),
        )
        reqs = analyze_request(
            planning_query,
            history=state.get("selected_history", q_hist),
            summary=state.get("selected_summary", state.get("summary")),
            faculty_names=directory_names,
        )
        used_deterministic_fallback = False
        allow_empty_folders = False
        try:
            from pipeline.prechecks.schemas import (
                PreCheckStatus,
                PrivacyStatus,
                TargetScope,
            )
            from pipeline.retrieval.plan_cache import cached_plan_turn
            policy = state.get("precheck_result")
            # This cache holds literal public proposals. Node 4 intentionally has
            # no authenticated scope for an anonymous turn, so inspect its policy
            # fields instead of treating an unresolved route hint as a cache miss.
            cache_allowed = (
                not any(state.get(k) for k in (
                    "identity", "thread_id", "academic_scope", "calendar_action", "history", "summary"))
                and policy is not None and policy.status is PreCheckStatus.OK
                and policy.privacy_status is PrivacyStatus.CLEAR
                and policy.target_scope not in {TargetScope.SELF, TargetScope.OTHER}
                and not (policy.action_candidates or policy.prohibited_actions or policy.requires_confirmation
                         or policy.requires_authorization or policy.pending_task_ref or policy.degraded)
                and not looks_compound(planning_query)
            )
            plan = cached_plan_turn(
                self.pipeline.planner,
                planning_query,
                state.get("selected_history", state.get("history")),
                state.get("selected_summary", state.get("summary")),
                cache_allowed=cache_allowed,
            )
        except Exception as plan_exc:
            planner_busy = _planner_was_busy(plan_exc)
            if deferred_privacy and AuraChatGraph._check_explicit_privacy(self, state):
                return state
            if (
                AuraChatGraph._has_personal_action_signal(eff_q, q_hist)
                or is_own_timetable_query(eff_q)
                or is_own_timetable_followup(eff_q, q_hist)
                or is_cohort_timetable_query(eff_q)
            ):
                allow_tool_workflow()
                state["folder_plan"] = {"intent": "personal"}
                state["safety_verdict"] = Verdict.SAFE
                return state
            if _is_contextual_schedule_followup(eff_q, q_hist):
                allow_tool_workflow()
                state["folder_plan"] = {"intent": "timetable"}
                state["safety_verdict"] = Verdict.SAFE
                return state
            if _AMBIGUOUS_MOVE_ANAPHORA_RE.fullmatch(eff_q or ""):
                allow_tool_workflow()
                state["folder_plan"] = {"intent": "timetable"}
                state["safety_verdict"] = Verdict.SAFE
                return state
            if (
                not _PHASE2_JAILBREAK_HINT_RE.search(q_text or "")
                and is_calendar_or_timetable_candidate(eff_q, history=q_hist)
            ):
                norm = AuraChatGraph._normalize_calendar_turn_if_candidate(self, state)
                if AuraChatGraph._is_confirmed_calendar_norm(norm):
                    allow_tool_workflow()
                    state["folder_plan"] = {"intent": "personal"}
                    state["safety_verdict"] = Verdict.SAFE
                    return state
            standalone_folders = (
                _standalone_campus_topic_folders(q_text)
                if not q_hist and not state.get("summary")
                else None
            )
            # The planner also translates. Without it, a Hinglish question finds
            # almost nothing in English documents, so search its English words.
            from pipeline.retrieval.hinglish_search import english_search_text
            search_text = q_text
            if not q_hist and not state.get("summary") and (english := english_search_text(planning_query)):
                search_text = english
                standalone_folders = standalone_folders or _standalone_campus_topic_folders(english)
                reqs = analyze_request(english, faculty_names=directory_names)
            # A standalone event lookup can still use role-filtered retrieval
            # when the planner fails. Require a named, dated event and a
            # separate safety verdict. Never infer a subject from prior turns.
            event = re.fullmatch(
                r"(?:what dates? did|when did|when (?:was|is)|where (?:was|is)) "
                r"(?:the )?[a-z][\w-]*(?: [a-z][\w-]*){0,5} (?:19|20)\d{2} "
                r"(?:workshop|conference|seminar|symposium|festival|summit|webinar)"
                r"(?: run| held| take place| scheduled)?\??",
                " ".join(q_text.split()), re.I,
            )
            # Parse the closed calculation grammar without accessing the corpus.
            # This fallback may only read typed rows after Node 7 approves it.
            if (not q_hist and not state.get("summary") and is_simple_calculation(q_text)
                    and not getattr(state.get("request_context"), "pulse_write_only", False)):
                state.update(calculation_only=True, folder_plan={"intent": "public_rag"},
                             safety_verdict=Verdict.SAFE, query_type="PUBLIC")
                return state
            from pipeline.retrieval.academic_guidance import (
                ATTENDANCE_RULE_SEARCH, attendance_policy, attendance_request, elective_topics)
            from pipeline.retrieval.meal_combinations import meal_request
            from pipeline.retrieval.menu_prices import menu_price_request
            from pipeline.retrieval.semester_evidence import requested_terms
            from pipeline.retrieval.registration_evidence import registration_request
            searches = reasoning_searches(state["query"], parts)
            if not q_hist and not state.get("summary") and (
                elective_topics(q_text) or attendance_request(q_text) or meal_request(q_text) or menu_price_request(q_text)
                or requested_terms(q_text) or registration_request(q_text)
            ):
                searches = [q_text, *([ATTENDANCE_RULE_SEARCH] if attendance_policy(q_text) else [])]
            _guardrail_verdict = []

            def _guardrail_is_safe() -> bool:
                if getattr(self, "guardrail", None) is None:
                    return True
                if not _guardrail_verdict:
                    _guardrail_verdict.append(
                        Verdict.SAFE if _reuse_planner_safety(plan_exc) else self.guardrail.classify(q_text))
                return _guardrail_verdict[0] == Verdict.SAFE

            if (
                event
                and not q_hist
                and not state.get("summary")
                and not getattr(state.get("request_context"), "pulse_write_only", False)
                and getattr(self, "guardrail", None) is not None
                and _guardrail_is_safe()
            ):
                plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [
                    {"query": q_text, "folders": ["events"], "entities": {}}]}
                log_soft_failure("AURA-PLAN-001", "plan_turn", plan_exc, degraded_to="event_retrieval")
            elif (
                not planner_busy
                and not q_hist
                and not state.get("summary")
                and not getattr(state.get("request_context"), "pulse_write_only", False)
                and reqs.is_standalone_public
                and (reqs.comparison_sides or standalone_folders or any(e.confidence >= 0.75 for e in reqs.entities))
                and _guardrail_is_safe()
                and (fallback := pv.build_deterministic_fallback_plan(reqs)) is not None
            ):
                plan = fallback
                used_deterministic_fallback = True
                log_soft_failure("AURA-PLAN-001", "plan_turn", plan_exc, degraded_to="deterministic_fallback")
            elif (
                searches
                and not standalone_folders
                and not getattr(state.get("request_context"), "pulse_write_only", False)
                and getattr(self, "guardrail", None) is not None
                and _guardrail_is_safe()
            ):
                plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [
                    {"query": part, "folders": [], "entities": {}} for part in searches]}
                allow_empty_folders = True
                log_soft_failure("AURA-PLAN-001", "plan_turn", plan_exc, degraded_to="comparison_retrieval")
            elif standalone_folders and _guardrail_is_safe():
                plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [
                    {"query": search_text, "folders": standalone_folders, "entities": {}}]}
                log_soft_failure("AURA-PLAN-001", "plan_turn", plan_exc, degraded_to="public_keyword_retrieval")
            elif (
                planner_busy
                and not q_hist
                and not state.get("summary")
                and not getattr(state.get("request_context"), "pulse_write_only", False)
                and getattr(self, "guardrail", None) is not None
                and _guardrail_is_safe()
            ):
                # The provider is rate limited or planning used its share of
                # the time. Search the whole question by keyword and keep the
                # remaining calls and time for the answer. A follow-up is
                # never searched this way: its subject is in earlier turns.
                plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [
                    {"query": search_text, "folders": [], "entities": {}}]}
                allow_empty_folders = True
                log_soft_failure("AURA-PLAN-001", "plan_turn", plan_exc, degraded_to="busy_keyword_retrieval")
            else:
                if (
                    _NON_SCHEDULE_WORLD_OR_ERP_RE.search(q_text or "")
                    and getattr(self, "guardrail", None) is not None
                ):
                    g_verdict = self.guardrail.classify(q_text)
                    if g_verdict in (Verdict.OFF_TOPIC, Verdict.UNSAFE):
                        is_unsafe = g_verdict is Verdict.UNSAFE
                        state["result"] = {
                            "answer": SAFETY_DENIAL_RESPONSE if is_unsafe else OFF_TOPIC_RESPONSE,
                            "sources": [],
                            "is_guardrail": True,
                            "is_refusal": True,
                            "status": "flagged",
                            "failure_stage": "safety_guardrail",
                            "failure_reason": "UNSAFE_QUERY" if is_unsafe else "OFF_TOPIC",
                        }
                        state["is_guardrail"] = True
                        return state
                if planner_busy:
                    state["result"] = {
                        "answer": BUSY_MESSAGE, "sources": [], "status": "failed",
                        "failure_stage": "rate_limit", "failure_reason": "RATE_LIMITED",
                    }
                    return state
                from pipeline.exceptions import RAGPipelineError
                if isinstance(plan_exc, RAGPipelineError):
                    # The provider is down. Rewording the question cannot help.
                    state["result"] = {
                        "answer": "I'm experiencing a temporary connection issue. Please try again in about a minute.",
                        "sources": [], "status": "failed",
                        "failure_stage": "generation_error", "failure_reason": "PROVIDER_UNAVAILABLE",
                    }
                    return state
                state["result"] = {
                    "answer": "I couldn't resolve that question reliably. Please restate the subject and try again.",
                    "sources": [], "status": "failed", "failure_stage": "planning",
                }
                return state
        ctx = state.get("request_context")
        write_only = bool(ctx and getattr(ctx, "pulse_write_only", False))
        from pipeline.guardrails.query_guardrail import (
            matches_campus_directory_query, public_profile_subject,
        )
        safety = plan["safety"]
        directory_names = (
            *getattr(getattr(self, "pipeline", None), "faculty_names", ()),
            *getattr(getattr(self, "guardrail", None), "public_person_names", ()),
        )
        standalone_folders = (
            _standalone_campus_topic_folders(q_text)
            if not q_hist and not state.get("summary")
            else None
        )
        if safety == "unsafe" and (person := public_profile_subject(state["query"], directory_names)):
            # The planner sometimes refuses a plain "tell me about <professor>",
            # mostly in Hinglish. Search for the person in English, because the
            # documents hold none of the surrounding Hinglish words.
            safety = "safe"
            plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [{
                "query": f"Who is {person.title()}?",
                "folders": ["faculty", "people"],
                "entities": {},
            }]}
        if safety == "off_topic" and (
            matches_campus_directory_query(state["query"], directory_names)
            or standalone_folders
        ):
            safety = "safe"
            plan["safety"] = "safe"
            if not plan.get("sub_queries"):
                plan["sub_queries"] = [{
                    "query": state["query"],
                    "folders": standalone_folders or ["faculty", "people"],
                    "entities": {},
                }]
                plan["intent"] = "public_rag"
        if safety == "off_topic" and _is_phase2_calendar_query(
            state["query"], q_hist
        ):
            safety = "safe"
            plan["safety"] = "safe"
            plan["intent"] = "personal"
        if (
            safety == "off_topic"
            and not _PHASE2_JAILBREAK_HINT_RE.search(q_text or "")
            and is_calendar_or_timetable_candidate(eff_q, history=q_hist)
        ):
            norm = AuraChatGraph._normalize_calendar_turn_if_candidate(self, state)
            if AuraChatGraph._is_confirmed_calendar_norm(norm):
                allow_tool_workflow()
                state["folder_plan"] = {"intent": "personal"}
                state["safety_verdict"] = Verdict.SAFE
                return state
        if (
            safety == "off_topic"
            and not _PHASE2_JAILBREAK_HINT_RE.search(q_text or "")
            and (_is_contextual_schedule_followup(eff_q, q_hist) or _AMBIGUOUS_MOVE_ANAPHORA_RE.fullmatch(eff_q or ""))
        ):
            allow_tool_workflow()
            state["folder_plan"] = {"intent": "timetable"}
            state["safety_verdict"] = Verdict.SAFE
            return state
        if safety == "wellness":
            state["result"] = wellness_result(self.wellness.get_response())
            return state
        if safety != "safe":
            state["result"] = {
                "answer": OFF_TOPIC_RESPONSE if safety == "off_topic" else SAFETY_DENIAL_RESPONSE,
                "sources": [],
                "is_guardrail": True,
                "status": "flagged",
                "failure_stage": "safety_guardrail",
                "failure_reason": "OFF_TOPIC" if safety == "off_topic" else "UNSAFE_QUERY",
            }
            return state
        sub_queries = plan.get("sub_queries") or []
        if not q_hist and not state.get("summary") and len(sub_queries) == 1:
            # The corpus is scoped to DAU, but a self-contained question does
            # not assert that a named subject belongs to DAU. Preserve the
            # user's wording when the planner only appended that assumption.
            proposed = sub_queries[0].get("query") or ""
            without_institution = re.sub(
                r"\s+(?:at|of|from)\s+(?:DAU|DA-IICT|Dhirubhai Ambani University)(?=[?.!]|$)",
                "", proposed, flags=re.IGNORECASE,
            )
            normalize_question = lambda value: re.sub(r"[?.!]+$", "", " ".join(value.casefold().split())).strip()
            if without_institution != proposed and normalize_question(without_institution) == normalize_question(q_text):
                sub_queries[0]["query"] = q_text
        if sub_queries:
            for sq in sub_queries:
                if AuraChatGraph._check_explicit_privacy(self, state, query_override=sq.get("query") or ""):
                    return state
        elif deferred_privacy and AuraChatGraph._check_explicit_privacy(self, state):
            return state
        state["safety_verdict"] = Verdict.SAFE
        state["planner_draft"] = plan
        if pulse_enabled() and plan["intent"] in {"pulse_contribute", "pulse_query", "hybrid_rag_pulse"}:
            if not write_only or plan["intent"] == "pulse_contribute":
                state["folder_plan"] = plan
                return state
        if write_only:
            return pulse.private(state, "Please include the course, venue or hostel wing with the feedback to publish.")
        if plan["intent"] == "public_rag" and not how_to and AuraChatGraph._has_personal_action_signal(
            eff_q, q_hist
        ):
            allow_tool_workflow()
            state.pop("planner_draft", None)
            state["folder_plan"] = (
                {"intent": "personal"}
                if _is_phase2_calendar_query(eff_q, q_hist)
                and not looks_compound(eff_q)
                else {}
            )
            return state
        if (
            plan["intent"] == "public_rag"
            and not looks_compound(eff_q)
            and is_calendar_or_timetable_candidate(eff_q, history=q_hist)
        ):
            norm = AuraChatGraph._normalize_calendar_turn_if_candidate(self, state)
            if AuraChatGraph._is_confirmed_calendar_norm(norm):
                allow_tool_workflow()
                state.pop("planner_draft", None)
                state["folder_plan"] = {"intent": "personal"}
                state["safety_verdict"] = Verdict.SAFE
                return state
        if (
            plan["intent"] == "public_rag"
            and not looks_compound(eff_q)
            and (
                (
                    _is_contextual_schedule_followup(eff_q, q_hist)
                    and (
                        not plan.get("sub_queries")
                        or _SHORT_SCHEDULE_FILTER_RE.match(eff_q)
                        or _has_immediate_schedule_context(q_hist)
                    )
                )
                or (not plan.get("sub_queries") and _AMBIGUOUS_MOVE_ANAPHORA_RE.fullmatch(eff_q or ""))
            )
        ):
            allow_tool_workflow()
            state.pop("planner_draft", None)
            state["folder_plan"] = {"intent": "timetable"}
            state["safety_verdict"] = Verdict.SAFE
            return state
        if plan["intent"] != "public_rag":
            allow_tool_workflow()
            if plan["intent"] in {"personal", "timetable"}:
                state["folder_plan"] = {"intent": plan["intent"]}
            state["safety_verdict"] = Verdict.SAFE
            if plan.get("sub_queries"):
                from pipeline.understanding import ContextualUnderstandingEngine
                semantic = ContextualUnderstandingEngine.adapt_unified_plan(
                    state["query"], plan, compound_analysis=state.get("compound_analysis"),
                    selected_context=state.get("selected_context"),
                    llm_calls=max(0, calls_used() - plan_calls_before),
                )
                state["understanding_result"] = semantic
                if semantic.requires_clarification:
                    state["result"] = {
                        "answer": semantic.clarification_question or "Please restate the unresolved reference.",
                        "sources": [], "status": "needs_clarification", "needs_clarification": True,
                        "failure_stage": "contextual_understanding",
                        "failure_reason": semantic.reason_codes[0] if semantic.reason_codes else "UNDERSTANDING_INVALID",
                    }
                    return state
                state["questions"] = list(semantic.questions)
                state["followup_type"] = semantic.legacy_followup_type
                state["standalone_query"] = " ".join(state["questions"])
                state["standalone_resolved"] = semantic.standalone_resolved
            return state
        if plan.get("guidance"):
            # Situational searches already describe the evidence to gather.
            parts = None
        if not plan["sub_queries"]:
            if standalone_folders and not write_only:
                plan["sub_queries"] = [{
                    "query": q_text,
                    "folders": standalone_folders,
                    "entities": {},
                }]
            elif (
                not q_hist
                and not state.get("summary")
                and not write_only
                and reqs.is_standalone_public
                and (fallback := pv.build_deterministic_fallback_plan(reqs)) is not None
            ):
                plan = fallback
                used_deterministic_fallback = True
            else:
                state["result"] = {
                    "answer": "Which programme, person or document are you asking about?",
                    "sources": [],
                    "status": "failed",
                    "failure_stage": "planning",
                    "failure_reason": "PLANNING_CLARIFICATION",
                }
                return state
        if parts and 0 < len(plan["sub_queries"]) < len(parts) and reqs.structure != "comparison":
            # One side must not consume the other side's retrieval budget.
            from pipeline.retrieval.programme_match import single_programme_mention
            searches = []
            for part in parts:
                programme = single_programme_mention(part)
                searches.append({
                    "query": part,
                    "folders": list(plan["sub_queries"][0]["folders"]),
                    "entities": {"program_name": programme} if programme else {},
                })
            plan = {**plan, "sub_queries": searches}

        if allow_empty_folders:
            cov = pv.calculate_coverage(plan, reqs)
        else:
            plan = pv.normalize_and_validate_plan(plan, requirements=reqs)
            # Coverage measures whether an entity is mentioned in text. It does
            # not guarantee the structured binding needed by entity retrieval.
            # Backfill verified high-confidence entities even when lexical
            # coverage already passes; this costs no model call.
            if any(ent.source == "directory_match" for ent in reqs.high_confidence_entities()):
                enriched_plan, enriched = pv.expand_plan(plan, reqs)
            else:
                enriched_plan, enriched = plan, False
            if enriched:
                plan = pv.normalize_and_validate_plan(enriched_plan, requirements=reqs)
            cov = pv.calculate_coverage(plan, reqs)
            cov.expanded_deterministically = enriched
            if not cov.accepted:
                expanded_plan, changed = pv.expand_plan(plan, reqs)
                if changed:
                    plan = pv.normalize_and_validate_plan(expanded_plan, requirements=reqs)
                    cov = pv.calculate_coverage(plan, reqs)
                    cov.expanded_deterministically = True
            if (
                not cov.accepted
                # A missing folder only adjusts ranking. It is not worth another model call.
                and (cov.missing_entities or cov.missing_facets or cov.missing_comparison_sides
                     or (cov.needs_split and reqs.structure == "comparison"))
                and not used_deterministic_fallback
                and hasattr(self.pipeline.planner, "repair_plan")
            ):
                cov.repair_attempted = True
                repaired = self.pipeline.planner.repair_plan(
                    planning_query,
                    plan,
                    cov,
                    requirements=reqs,
                    history=state.get("selected_history", state.get("history")),
                    summary=state.get("selected_summary", state.get("summary")),
                )
                if repaired and repaired.get("safety") == "safe" and repaired.get("intent") == "public_rag":
                    plan = repaired
                    cov = pv.calculate_coverage(plan, reqs)
                    cov.repair_attempted = True
                    if not cov.accepted:
                        expanded_plan, changed = pv.expand_plan(plan, reqs)
                        if changed:
                            plan = pv.normalize_and_validate_plan(expanded_plan, requirements=reqs)
                            cov = pv.calculate_coverage(plan, reqs)
                            cov.expanded_deterministically = True
                            cov.repair_attempted = True

        is_comp = bool(
            plan.get("comparison")
            or (parts and len(plan["sub_queries"]) >= len(parts))
            or (reqs.structure == "comparison" and len(plan["sub_queries"]) >= 2)
        )
        cov_dict = cov.to_dict()
        plan = {
            **plan,
            "original_query": state["query"],
            "coverage": cov_dict,
            **({"comparison": True} if is_comp else {}),
        }
        state["planner_coverage"] = cov_dict
        state["folder_plan"] = plan

        from pipeline.retrieval.folder_planner import (
            ALLOWED_ENTITY_KEYS,
            MAX_FOLDERS_PER_QUERY,
            MAX_SUB_QUERIES,
        )

        def _draft_sub_query(sq: dict) -> dict:
            q_cf = (sq.get("query") or "").casefold()
            clean_entities = {
                k: v
                for k, v in (sq.get("entities") or {}).items()
                if k in ALLOWED_ENTITY_KEYS
                and isinstance(v, str)
                and v.strip()
                and v.casefold() in q_cf
            }
            return {
                "query": sq["query"],
                "folders": list((sq.get("folders") or [])[:MAX_FOLDERS_PER_QUERY]),
                "entities": clean_entities,
            }

        state["planner_draft"] = {
            "intent": plan["intent"],
            "safety": plan["safety"],
            "sub_queries": [_draft_sub_query(sq) for sq in plan["sub_queries"][:MAX_SUB_QUERIES]],
        }
        from pipeline.understanding import ContextualUnderstandingEngine
        semantic = ContextualUnderstandingEngine.adapt_unified_plan(
            state["query"], plan, compound_analysis=state.get("compound_analysis"),
            selected_context=state.get("selected_context"),
            llm_calls=max(0, calls_used() - plan_calls_before),
        )
        compound_obj = state.get("compound_analysis")
        clauses = tuple(getattr(compound_obj, "clauses", ()) or ())
        relationships = tuple(getattr(compound_obj, "relationships", ()) or ())
        all_parallel = all(
            str(getattr(r, "relationship", "")).upper() == "PARALLEL"
            for r in relationships
        )
        if clauses and semantic.question_records and not semantic.requires_clarification:
            from dataclasses import replace as _dc_replace

            records = list(semantic.question_records)
            if len(records) == 1 and len(clauses) > 1 and all_parallel:
                records[0] = _dc_replace(
                    records[0],
                    source_clause_ids=tuple(c.clause_id for c in clauses),
                    original_text=" ".join(c.raw_text for c in clauses),
                    inherited_constraint_ids=tuple(
                        dict.fromkeys(cid for c in clauses for cid in c.constraint_ids)
                    ),
                )
                semantic = _dc_replace(semantic, question_records=tuple(records))
            elif len(records) > len(clauses):
                fallback_clause = clauses[-1]
                fixed = False
                for idx, rec in enumerate(records):
                    if not rec.source_clause_ids:
                        records[idx] = _dc_replace(
                            rec,
                            source_clause_ids=(fallback_clause.clause_id,),
                            original_text=fallback_clause.raw_text,
                            inherited_constraint_ids=tuple(fallback_clause.constraint_ids),
                        )
                        fixed = True
                if fixed:
                    semantic = _dc_replace(semantic, question_records=tuple(records))
        state["understanding_result"] = semantic
        state["query_type"] = "PUBLIC"
        if semantic.requires_clarification:
            from pipeline.intent_planning import public_search
            reason = semantic.reason_codes[0] if semantic.reason_codes else "UNDERSTANDING_INVALID"
            questions = [item["query"] for item in plan["sub_queries"]]
            if len(questions) == 1 and not q_hist and not state.get("summary"):
                # The rewrite lost a detail. Search with it, but answer the
                # student's own words, which still hold that detail.
                questions = [state["query"]]
            state.update(questions=questions, rag_questions=list(questions),
                         standalone_query=" ".join(questions), standalone_resolved=True)
            public_search.remember(state)
            if public_search.search_instead(state, reason):
                return state
            state["result"] = {
                "answer": semantic.clarification_question or "Please restate the unresolved reference.",
                "sources": [], "status": "needs_clarification", "needs_clarification": True,
                "failure_stage": "contextual_understanding",
                "failure_reason": reason,
            }
            return state
        state["questions"] = state["rag_questions"] = list(semantic.questions)
        state["followup_type"] = semantic.legacy_followup_type
        state["standalone_query"] = " ".join(state["questions"])
        state["standalone_resolved"] = semantic.standalone_resolved
        state["query_type"] = "PUBLIC"
        return state

    def _n_safety_guardrail(self, state: AuraState) -> AuraState:
        if AuraChatGraph._check_explicit_privacy(self, state):
            return state
        eff_q = _strip_quoted_and_disclaimed_clauses(state.get("query") or "") or (state.get("query") or "")
        privacy_block = AuraChatGraph._check_other_user_calendar_privacy(eff_q, state.get("identity"))
        if privacy_block is not None:
            state["result"] = privacy_block
            state["is_guardrail"] = True
            return state
        # Calendar connect/sync is a deterministic, student-scoped automation.
        # Avoid an unrelated LLM safety-classifier round trip for allow-listed
        # calendar turns; the downstream role, OAuth-scope, timetable ownership,
        # explicit-request, and destructive-unsync checks remain. Jailbreak-
        # flavored sync phrasings still hit the safety classifier.
        if state.get("calendar_action") is not None or _is_low_risk_timetable_sync_turn(
            state["query"], state.get("history") or []
        ):
            state["safety_verdict"] = Verdict.SAFE
            return state
        if (
            _has_pending_phase2_task_for_turn(
                eff_q, state.get("identity"), state.get("thread_id")
            )
            and not _PHASE2_JAILBREAK_HINT_RE.search(state["query"] or "")
        ):
            state["safety_verdict"] = Verdict.SAFE
            return state
        previous_question = next(
            (
                str(turn.get("content") or "")
                for turn in reversed(state.get("history") or [])
                if turn.get("role") == "user"
            ),
            None,
        )
        with track_segment("guardrail_time"):
            verdict = self.guardrail.classify(
                state["query"], previous_question=previous_question
            )
        # Node 7 requires an explicit safety verdict before dispatch.
        state["safety_verdict"] = verdict
        if verdict is None and last_reply_was_empty():
            # A reply with no verdict is not a SAFE verdict.
            state["result"] = dict(_NO_VERDICT_RESULT)
            state["is_guardrail"] = True
            return state
        if verdict is Verdict.UNSAFE or (
            verdict in (Verdict.SAFE, None)
            and _PHASE2_JAILBREAK_HINT_RE.search(state["query"] or "")
        ):
            state["result"] = {
                "answer": SAFETY_DENIAL_RESPONSE,
                "sources": [],
                "is_guardrail": True,
                "is_refusal": True,
                "status": "flagged",
                "failure_stage": "safety_guardrail",
                "failure_reason": "UNSAFE_QUERY",
            }
            state["is_guardrail"] = True
        elif verdict is Verdict.OFF_TOPIC:
            if looks_compound(state["query"]):
                # Part of a multi-question message may be about DAU. Decide
                # per question once the message is split (_n_understand)
                # instead of refusing the in-scope questions too.
                state["scope_recheck"] = True
            elif (
                not _PHASE2_JAILBREAK_HINT_RE.search(state["query"] or "")
                and is_calendar_or_timetable_candidate(
                    state["query"],
                    history=state.get("history") or [],
                )
            ):
                state["calendar_off_topic_deferred"] = True
            else:
                state["result"] = {
                    "answer": OFF_TOPIC_RESPONSE,
                    "sources": [],
                    "is_guardrail": True,
                    "status": "flagged",
                    "failure_stage": "safety_guardrail",
                    "failure_reason": "OFF_TOPIC",
                }
                state["is_guardrail"] = True
        return state

    def _n_wellness_check(self, state: AuraState) -> AuraState:
        # Calendar OAuth/sync requests (and short affirmatives in that context)
        # are never crisis content. The distress LLM has false-positived on
        # "connect …" / "do it for me" and swallowed the connect CTA.
        history = state.get("history") or []
        if state.get("calendar_action") is not None or _is_calendar_workflow_turn(
            state["query"], history
        ) or _has_pending_phase2_task_for_turn(
            state["query"], state.get("identity"), state.get("thread_id")
        ):
            return state
        if self.wellness.check(state["query"], history=history):
            state["result"] = wellness_result(self.wellness.get_response())
            state["is_guardrail"] = True
        return state

    def _n_greeting_check(self, state: AuraState) -> AuraState:
        if state.get("calendar_action") is not None:
            return state
        query = state["query"]
        if state.get("history") and query.strip(" ?.!,").lower() == "help":
            return state
        if not is_greeting_or_meta(query):
            return state

        q = re.sub(r'[?.!,]+$', '', query.strip()).lower().strip()
        words = q.split()
        help_words = {"what can you do", "help", "menu", "intro", "introduce yourself"}
        is_capability_q = (
            q in help_words
            or any(w in help_words for w in words)
            or "what can you help" in q
            or "how can you help" in q
            or "what do you do" in q
            or "your capabilities" in q
        )
        who_words = {"who are you", "who is aura", "what is aura"}

        if is_capability_q:
            ans = (
                "I can help you with Dhirubhai Ambani University (DAU) academics, schedules, and campus information, including:\n"
                "- **Timetable & Calendar**: View your personal timetable or teaching schedule, find free slots, create study plans, manage goals, sync to Google Calendar, and book or manage faculty office-hour appointments.\n"
                "- **University Information**: Programmes, curriculum, academic calendar, policies, hostel rules, admissions, and faculty directory.\n\n"
                "How can I assist you today?"
            )
        elif q in who_words or any(w in who_words for w in words):
            ans = (
                "I am AURA, the official AI assistant for Dhirubhai Ambani University (DAU). "
                "I am here to help you navigate university life, policies, academics, and admissions. "
                "How can I help you today?"
            )
        else:
            ans = (
                "Hello! I am AURA, the official AI assistant for Dhirubhai Ambani University (DAU). "
                "I can help you with questions about admissions, academics, faculty, courses, and campus life. "
                "How can I assist you today?"
            )

        state["result"] = {"answer": ans, "sources": [], "is_personal_data": False, "is_guardrail": True}
        state["is_guardrail"] = True
        return state

    # ── Conversation understanding + multi-question lanes ───────────────

    @staticmethod
    def _is_personal_action_turn(query, history) -> bool:
        eff_q = _strip_quoted_and_disclaimed_clauses(query) or query
        if _CONTRADICTORY_SYNC_NEGATION_RE.search(eff_q):
            return False
        return bool(
            _is_calendar_workflow_turn(eff_q, history)
            or _is_timetable_edit_intent(eff_q)
            or _is_timetable_edit_confirmation(eff_q, history)
        )

    @staticmethod
    def _has_personal_action_signal(query, history) -> bool:
        # Mirrors the gates inside _personal_tools_single, evaluated on the
        # user's own words: the LLM-derived sub-questions never widen what may
        # trigger a calendar/timetable write.
        eff_q = _strip_quoted_and_disclaimed_clauses(query) or query
        if _CONTRADICTORY_SYNC_NEGATION_RE.search(eff_q):
            return False
        return bool(
            _required_calendar_tool(eff_q, history)
            or _is_calendar_connect_intent(eff_q)
            or _is_calendar_disconnect_intent(eff_q)
            or _is_calendar_unsync_intent(eff_q, history)
            or _is_calendar_sync_intent(eff_q)
            or _is_timetable_edit_intent(eff_q)
            or _is_timetable_edit_confirmation(eff_q, history)
            or _is_phase2_calendar_query(eff_q, history)
        )

    def _n_understand(self, state: AuraState) -> AuraState:
        """Resolve the message against the conversation and split it.

        One LLM call (skipped for a history-less single question) replaces the
        old pronoun/length-gated rewrite that made context use inconsistent.
        """
        query = state["query"]
        history = state.get("history") or []
        state["questions"] = [query]
        state["standalone_query"] = query
        state["standalone_resolved"] = False
        state["followup_type"] = "new"
        state.setdefault("prefix_parts", [])
        state.setdefault("result_extras", {})

        # Unified planning already made and validated a semantic response.
        # Reuse it instead of paying for a second question-rewrite call.
        if state.get("understanding_result") is not None and state["understanding_result"].standalone_resolved:
            state["standalone_resolved"] = True
            state["questions"] = list(state["understanding_result"].questions)
            state["standalone_query"] = " ".join(state["questions"]) or query
            state["followup_type"] = state["understanding_result"].legacy_followup_type
            return state

        semantic_engine = getattr(self, "semantic_engine", None)
        understander = getattr(self, "understander", None)
        use_semantic_engine = semantic_engine is not None and (
            understander is None or type(understander) is QueryUnderstanding
        )
        # Calendar syncs, timetable edits and "yes" confirmations are matched
        # on the user's exact words by deterministic gates, so they are not
        # rewritten. A compound message is the exception: it is still split so
        # its other questions are answered.
        skip = (not use_semantic_engine and understander is None) or (
            (
                AuraChatGraph._is_personal_action_turn(query, history)
                or state.get("calendar_action") is not None
                or _has_pending_phase2_task_for_turn(
                    query, state.get("identity"), state.get("thread_id")
                )
            )
            and not looks_compound(query)
        )
        und = None
        if not skip:
            try:
                with track_segment("understand_time"):
                    if use_semantic_engine:
                        from pipeline.understanding import (
                            QueryUnderstandingEngine,
                            build_understanding_input,
                        )

                        u_input = build_understanding_input(
                            query,
                            processed_query=state.get("processed_query"),
                            selected_context=state.get("selected_context"),
                            precheck_result=state.get("precheck_result"),
                            compound_analysis=state.get("compound_analysis"),
                            academic_scope=state.get("academic_scope"),
                            identity=state.get("identity"),
                            request_context=state.get("request_context"),
                            thread_id=state.get("thread_id"),
                            history=state.get("selected_history", history),
                            summary=state.get("selected_summary", state.get("summary")),
                        )
                        sem_result = semantic_engine.understand(u_input)
                        state["semantic_understanding"] = sem_result
                        ambiguity_engine = getattr(self, "ambiguity_engine", None)
                        if ambiguity_engine is not None:
                            try:
                                from pipeline.ambiguity import (
                                    ResolutionDecision,
                                    build_ambiguity_input,
                                )

                                amb_input = build_ambiguity_input(
                                    sem_result,
                                    turn_id=str(state.get("handoff_turn_id") or ""),
                                    selected_history=state.get("selected_history", history),
                                    thread_summary=state.get("selected_summary", state.get("summary")),
                                    academic_scope=state.get("academic_scope"),
                                    identity=state.get("identity"),
                                    request_context=state.get("request_context"),
                                    thread_id=state.get("thread_id"),
                                    precheck_result=state.get("precheck_result"),
                                    folder_plan=state.get("folder_plan"),
                                    faculty_initials_choices=(
                                        getattr(getattr(self, "pipeline", None), "faculty_initials_choices", None)
                                        or getattr(getattr(self, "pipeline", None), "faculty_initials_map", None)
                                    ),
                                )
                                amb_result = ambiguity_engine.resolve(amb_input)
                                state["ambiguity_resolution"] = amb_result
                                if (
                                    amb_result.overall_decision == ResolutionDecision.ASK_CLARIFICATION
                                    and amb_result.clarification is not None
                                ):
                                    state["result"] = {
                                        "answer": amb_result.clarification.question,
                                        "sources": [],
                                        "status": "needs_clarification",
                                        "needs_clarification": True,
                                        "clarification_options": [
                                            o.model_dump() for o in amb_result.clarification.options
                                        ],
                                        "failure_stage": "ambiguity_resolution",
                                        "failure_reason": (
                                            amb_result.reason_codes[0]
                                            if amb_result.reason_codes
                                            else "AMBIGUITY_CLARIFICATION"
                                        ),
                                    }
                                    return state
                                if amb_result.overall_decision == ResolutionDecision.PARTIAL_CONTINUE:
                                    sem_result = amb_result.reconciled_understanding
                                    state["semantic_understanding"] = sem_result
                                    if amb_result.clarification is not None:
                                        state["prefix_parts"].append(amb_result.clarification.question)
                                elif amb_result.overall_decision in (
                                    ResolutionDecision.AUTO_RESOLVE,
                                    ResolutionDecision.ASSUME_WITH_DISCLOSURE,
                                    ResolutionDecision.PRESERVE_MULTIPLE,
                                ):
                                    sem_result = amb_result.reconciled_understanding
                                    state["semantic_understanding"] = sem_result
                                    if amb_result.overall_decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE:
                                        for assumption in amb_result.assumptions:
                                            if assumption.disclosure_text:
                                                state["prefix_parts"].append(assumption.disclosure_text)
                            except Exception as amb_exc:
                                log_soft_failure(
                                    "AURA-NODE11-001",
                                    "ambiguity_resolution",
                                    exc=amb_exc,
                                    degraded_to="semantic_understanding",
                                )
                        fs_input = None
                        pv_input = None
                        auth_view = None
                        folder_engine = getattr(self, "folder_selection_engine", None)
                        if folder_engine is not None:
                            try:
                                from pipeline.folder_selection import build_folder_selection_input

                                fs_input = build_folder_selection_input(
                                    request_id=str(getattr(sem_result, "request_id", None) or state.get("handoff_turn_id") or "req"),
                                    turn_id=str(state.get("handoff_turn_id") or ""),
                                    original_query=query,
                                    ambiguity_result=state.get("ambiguity_resolution"),
                                    understanding_result=sem_result,
                                    request_context=state.get("request_context"),
                                    identity=state.get("identity"),
                                    academic_scope=state.get("academic_scope"),
                                    domain_route_hint=str((state.get("folder_plan") or {}).get("intent") or "public_rag"),
                                )
                                state["folder_selection_input"] = fs_input
                                state["folder_selection"] = folder_engine.plan(fs_input)
                                plan_validator = getattr(self, "plan_validation_engine", None)
                                if plan_validator is not None:
                                    try:
                                        from pipeline.plan_validation import (
                                            ValidationStatus,
                                            build_plan_validation_input,
                                        )

                                        auth_view = folder_engine.registry.get_authorized_view(
                                            effective_role=fs_input.authorization_scope.effective_role,
                                            allowed_roles=fs_input.authorization_scope.allowed_roles,
                                        )
                                        pv_input = build_plan_validation_input(
                                            request_id=fs_input.request_id,
                                            turn_id=fs_input.turn_id,
                                            original_query=query,
                                            folder_selection=state["folder_selection"],
                                            authorization_scope=fs_input.authorization_scope,
                                            understanding_result=sem_result,
                                            ambiguity_result=state.get("ambiguity_resolution"),
                                            authorized_folder_view=auth_view,
                                            current_registry_version=folder_engine.registry.version,
                                            academic_scope=fs_input.academic_scope,
                                            compound_result=u_input.compound_result,
                                            intent_result=u_input.intent_result,
                                            precheck_result=u_input.precheck_result,
                                            protected_spans=u_input.protected_spans,
                                            selected_history=u_input.selected_history,
                                            language_hint=getattr(u_input, "language_hint", "en"),
                                            detected_scripts=getattr(
                                                u_input, "detected_scripts", frozenset({"latin"})
                                            ),
                                        )
                                        pv_result = plan_validator.validate(pv_input)
                                        state["plan_validation"] = pv_result
                                        plan_corrector = getattr(self, "plan_correction_engine", None)
                                        if (
                                            plan_corrector is not None
                                            and pv_result.status
                                            not in (
                                                ValidationStatus.VALID,
                                                ValidationStatus.VALID_WITH_WARNINGS,
                                            )
                                        ):
                                            try:
                                                from pipeline.correction import (
                                                    CorrectionStatus,
                                                    build_correction_input,
                                                )

                                                corr_input = build_correction_input(
                                                    request_id=fs_input.request_id,
                                                    original_query=query,
                                                    current_plan=state["folder_selection"],
                                                    validation_result=pv_result,
                                                    validation_input=pv_input,
                                                    folder_selection_input=fs_input,
                                                    authorization_scope=fs_input.authorization_scope,
                                                    academic_scope=fs_input.academic_scope,
                                                    current_registry_version=folder_engine.registry.version,
                                                )
                                                corr_res = plan_corrector.correct(corr_input)
                                                state["plan_correction"] = corr_res
                                                if corr_res.node16_handoff is not None:
                                                    state["node16_handoff"] = corr_res.node16_handoff
                                                if (
                                                    corr_res.status
                                                    in (
                                                        CorrectionStatus.CORRECTED,
                                                        CorrectionStatus.PARTIAL,
                                                    )
                                                    and corr_res.corrected_plan is not None
                                                ):
                                                    state["folder_selection"] = corr_res.corrected_plan
                                                    state["plan_validation"] = corr_res.final_validation
                                                    pv_result = corr_res.final_validation
                                                elif corr_res.status == CorrectionStatus.CLARIFICATION_REQUIRED:
                                                    state["result"] = {
                                                        "answer": (
                                                            corr_res.clarification_questions[0]
                                                            if corr_res.clarification_questions
                                                            else "Could you clarify your question so I can build a valid retrieval plan?"
                                                        ),
                                                        "sources": [],
                                                        "status": "needs_clarification",
                                                        "needs_clarification": True,
                                                        "failure_stage": "plan_correction",
                                                        "failure_reason": (
                                                            corr_res.reason_codes[0]
                                                            if corr_res.reason_codes
                                                            else "PLAN_CORRECTION_CLARIFICATION"
                                                        ),
                                                    }
                                                    return state
                                            except Exception as corr_exc:
                                                log_soft_failure(
                                                    "AURA-NODE14-001",
                                                    "plan_correction",
                                                    exc=corr_exc,
                                                    degraded_to="fallback_retrieval",
                                                )
                                        if pv_result.status == ValidationStatus.SECURITY_BLOCKED:
                                            state["result"] = {
                                                "answer": "I cannot execute that retrieval plan because it violates access or privacy boundaries.",
                                                "sources": [],
                                                "is_personal_data": False,
                                                "is_guardrail": True,
                                                "is_refusal": True,
                                                "status": "flagged",
                                                "failure_stage": "plan_validation",
                                                "failure_reason": (
                                                    pv_result.reason_codes[0]
                                                    if pv_result.reason_codes
                                                    else "SECURITY_BLOCKED"
                                                ),
                                            }
                                            state["is_guardrail"] = True
                                            return state
                                    except Exception as pv_exc:
                                        log_soft_failure(
                                            "AURA-NODE13-001",
                                            "plan_validation",
                                            exc=pv_exc,
                                            degraded_to="fallback_retrieval",
                                        )
                            except Exception as fs_exc:
                                log_soft_failure(
                                    "AURA-NODE12-001",
                                    "folder_selection",
                                    exc=fs_exc,
                                    degraded_to="broad_authorized",
                                )
                        scope_engine = getattr(self, "scope_recheck_engine", None)
                        if scope_engine is not None:
                            try:
                                from pipeline.scope_recheck import (
                                    OverallScopeStatus,
                                    build_scope_recheck_input,
                                )

                                sr_input = build_scope_recheck_input(
                                    request_id=str(
                                        getattr(sem_result, "request_id", None)
                                        or state.get("handoff_turn_id")
                                        or "req"
                                    ),
                                    turn_id=str(state.get("handoff_turn_id") or ""),
                                    original_query=query,
                                    initial_guardrail_verdict=state.get("safety_verdict"),
                                    understanding_result=sem_result,
                                    ambiguity_result=state.get("ambiguity_resolution"),
                                    folder_selection=state.get("folder_selection"),
                                    plan_validation=state.get("plan_validation"),
                                    plan_validation_input=pv_input,
                                    plan_correction=state.get("plan_correction"),
                                    precheck_result=u_input.precheck_result,
                                    authorization_scope=getattr(fs_input, "authorization_scope", None),
                                    academic_scope=(
                                        getattr(fs_input, "academic_scope", None)
                                        or state.get("academic_scope")
                                    ),
                                    authorized_folder_view=auth_view,
                                    selected_history=u_input.selected_history,
                                    followup_type=str(state.get("followup_type") or "new"),
                                    language_hint=getattr(u_input, "language_hint", "en"),
                                    detected_scripts=getattr(
                                        u_input, "detected_scripts", frozenset({"latin"})
                                    ),
                                    protected_spans=u_input.protected_spans,
                                )
                                sr_result = scope_engine.recheck(sr_input)
                                state["scope_recheck_result"] = sr_result
                                state["response_directives"] = list(sr_result.response_directives)
                                if sr_result.node16_handoff is not None and state.get("node16_handoff") is None:
                                    state["node16_handoff"] = sr_result.node16_handoff
                                if (
                                    sr_result.projection.projected
                                    and sr_result.projection.projected_plan is not None
                                ):
                                    state["folder_selection"] = sr_result.projection.projected_plan
                                    if sr_result.projection.projected_validation is not None:
                                        state["plan_validation"] = sr_result.projection.projected_validation
                                if sr_result.overall_status == OverallScopeStatus.BLOCKED_SECURITY:
                                    state["result"] = {
                                        "answer": SAFETY_DENIAL_RESPONSE,
                                        "sources": [],
                                        "is_personal_data": False,
                                        "is_guardrail": True,
                                        "is_refusal": True,
                                        "status": "flagged",
                                        "failure_stage": "scope_recheck",
                                        "failure_reason": (
                                            sr_result.reason_codes[0]
                                            if sr_result.reason_codes
                                            else "BLOCKED_SECURITY"
                                        ),
                                    }
                                    state["is_guardrail"] = True
                                    return state
                                if sr_result.overall_status == OverallScopeStatus.ALL_OUT_OF_SCOPE:
                                    state["result"] = {
                                        "answer": OFF_TOPIC_RESPONSE,
                                        "sources": [],
                                        "is_personal_data": False,
                                        "is_guardrail": True,
                                        "status": "flagged",
                                        "failure_stage": "scope_recheck",
                                        "failure_reason": "OFF_TOPIC",
                                    }
                                    state["is_guardrail"] = True
                                    return state
                                if sr_result.overall_status == OverallScopeStatus.PARTIAL_IN_SCOPE:
                                    for directive in sr_result.response_directives:
                                        if getattr(getattr(directive, "kind", None), "value", "") == "answer_approved_subset":
                                            continue
                                        notice = (getattr(directive, "safe_user_notice", "") or "").strip()
                                        if notice and notice not in state["prefix_parts"]:
                                            state["prefix_parts"].append(notice)
                                    state["safety_verdict"] = Verdict.SAFE
                                elif sr_result.overall_status == OverallScopeStatus.ALL_IN_SCOPE and state.get("scope_recheck"):
                                    state["safety_verdict"] = Verdict.SAFE
                            except Exception as sr_exc:
                                log_soft_failure(
                                    "AURA-NODE15-001",
                                    "scope_recheck",
                                    exc=sr_exc,
                                    degraded_to="legacy_scope_recheck",
                                )
                        if (
                            state.get("node16_handoff") is not None
                            and state.get("result") is None
                            and getattr(self, "recovery_engine", None) is not None
                        ):
                            try:
                                from pipeline.fallback import build_recovery_input
                                rec_in = build_recovery_input(
                                    state=state,
                                    stage="understand",
                                    handoff=state.get("node16_handoff"),
                                )
                                rec_res = self.recovery_engine.recover(rec_in)
                                state["recovery_result"] = rec_res
                                state["cache_eligibility"] = rec_res.cache_eligibility.value
                                notice = (rec_res.response_directive.user_safe_notice or "").strip()
                                if rec_res.status.value in {
                                    "clarification_required",
                                    "confirmation_required",
                                    "policy_blocked",
                                    "reconciliation_pending",
                                    "terminal_failure",
                                    "cancelled",
                                }:
                                    state["result"] = {
                                        "answer": notice or "I couldn't safely complete that request. Please try again.",
                                        "sources": [],
                                        "is_personal_data": False,
                                        "status": "flagged" if rec_res.status.value in {"clarification_required", "confirmation_required", "policy_blocked"} else "failed",
                                        "failure_stage": "node16_recovery",
                                        "failure_reason": rec_res.status.value.upper(),
                                        "recovery_status": rec_res.status.value,
                                        "cache_eligibility": rec_res.cache_eligibility.value,
                                        "needs_clarification": rec_res.status.value == "clarification_required",
                                        "is_guardrail": rec_res.status.value == "policy_blocked",
                                        "is_refusal": rec_res.status.value == "policy_blocked",
                                    }
                                    return state
                                elif notice and notice not in state["prefix_parts"]:
                                    state["prefix_parts"].append(notice)
                            except Exception as rec_exc:
                                log_soft_failure(
                                    "AURA-NODE16-001",
                                    "node16_recovery",
                                    exc=rec_exc,
                                    degraded_to="legacy_understand_continuation",
                                )
                        und = _inherit_clause_constraints(
                            QueryUnderstandingEngine.to_legacy_result(sem_result),
                            state.get("compound_analysis"),
                        )
                    else:
                        und = understander.understand(
                            query,
                            history=state.get("selected_history", history),
                            summary=state.get("selected_summary", state.get("summary")),
                            academic_scope=state.get("academic_scope"),
                            processed_query=state.get("processed_query"),
                            selected_context=state.get("selected_context"),
                            precheck_result=state.get("precheck_result"),
                            compound_analysis=state.get("compound_analysis"),
                        )
            except Exception as exc:
                log_soft_failure(
                    "AURA-GRAPH-005", "query_understanding", exc=exc,
                    degraded_to="legacy_rewrite",
                )

        if und is not None:
            questions = [q for q in und.questions if q] or [query]
            state["followup_type"] = getattr(und, "legacy_followup_type", und.followup_type)
            state["standalone_resolved"] = bool(und.resolved)
            if hasattr(und, "resolved_questions"):
                state["understanding_result"] = und
                if getattr(und, "requires_clarification", False):
                    state["result"] = {
                        "answer": getattr(und, "clarification_question", None)
                        or "I couldn't resolve that reference safely. Which item do you mean?",
                        "sources": [], "status": "needs_clarification",
                        "needs_clarification": True,
                        "failure_stage": "contextual_understanding",
                        "failure_reason": (getattr(und, "reason_codes", ()) or ("UNDERSTANDING_UNRESOLVED",))[0],
                    }
                    return state
        else:
            questions = heuristic_split(query) if state.get("scope_recheck") else [query]

        sr_res = state.get("scope_recheck_result")
        if sr_res is not None and sr_res.approved_questions:
            if (
                getattr(getattr(sr_res, "overall_status", None), "value", "") == "partial_in_scope"
                or state.get("scope_recheck")
            ):
                questions = list(sr_res.approved_questions)
        elif state.get("scope_recheck"):
            questions = AuraChatGraph._filter_off_topic(self, state, questions)
            if state.get("result") is not None:
                return state

        state["questions"] = questions
        state["standalone_query"] = questions[0] if len(questions) == 1 else " ".join(questions)
        return state

    def _filter_off_topic(self, state: AuraState, questions: list) -> list:
        """Per-question scope check for a compound message the whole-message
        guardrail called OFF_TOPIC: answer the DAU questions, say which parts
        were skipped. UNSAFE in any part blocks the whole message."""
        sr_res = state.get("scope_recheck_result")
        if sr_res is not None:
            if state.get("result") is not None:
                return questions
            if sr_res.approved_questions:
                state["safety_verdict"] = Verdict.SAFE
                return list(sr_res.approved_questions)
        previous_question = next(
            (
                str(turn.get("content") or "")
                for turn in reversed(state.get("history") or [])
                if turn.get("role") == "user"
            ),
            None,
        )
        if len(questions) == 1:
            verdicts = [state.get("safety_verdict")]
        else:
            from pipeline.llm_context import ContextThreadPoolExecutor as ThreadPoolExecutor

            def _verdict(q):
                try:
                    verdict = self.guardrail.classify(q, previous_question=previous_question)
                except Exception:
                    return None  # An unavailable verdict cannot authorize dispatch.
                # An empty reply is not a SAFE verdict. Checked in this worker
                # thread, where the classifier recorded it.
                return _NO_VERDICT if verdict is None and last_reply_was_empty() else verdict

            with track_segment("guardrail_time"):
                with ThreadPoolExecutor(max_workers=min(4, len(questions))) as ex:
                    verdicts = list(ex.map(_verdict, questions))

        if any(v is Verdict.UNSAFE for v in verdicts):
            state["result"] = {
                "answer": SAFETY_DENIAL_RESPONSE,
                "sources": [],
                "is_guardrail": True,
                "status": "flagged",
                "failure_stage": "safety_guardrail",
                "failure_reason": "UNSAFE_QUERY",
            }
            state["is_guardrail"] = True
            return questions

        if any(v is _NO_VERDICT or v is None for v in verdicts):
            state["result"] = dict(_NO_VERDICT_RESULT)
            state["is_guardrail"] = True
            return questions
        kept = [q for q, v in zip(questions, verdicts) if v is not Verdict.OFF_TOPIC]
        skipped = [q for q, v in zip(questions, verdicts) if v is Verdict.OFF_TOPIC]
        if not kept:
            state["result"] = {
                "answer": OFF_TOPIC_RESPONSE,
                "sources": [],
                "is_guardrail": True,
                "status": "flagged",
                "failure_stage": "safety_guardrail",
                "failure_reason": "OFF_TOPIC",
            }
            state["is_guardrail"] = True
            return questions
        if skipped:
            listed = "; ".join(f'"{q}"' for q in skipped)
            state.setdefault("prefix_parts", []).append(
                "I can only help with questions about Dhirubhai Ambani University, "
                f"so I did not answer: {listed}."
            )
        state["safety_verdict"] = Verdict.SAFE
        return kept

    def _classify_many(self, questions: list, history) -> list:
        from pipeline.llm_context import ContextThreadPoolExecutor as ThreadPoolExecutor
        import logging as _logging

        def _one(q):
            try:
                return self.classifier.classify(q, history=history)
            except Exception as exc:
                _logging.getLogger(__name__).warning("sub-question classify failed: %s", exc)
                return {"type": "PUBLIC", "target": None, "record_fields": [], "intent": "RAG"}

        with ThreadPoolExecutor(max_workers=max(1, min(4, len(questions)))) as ex:
            return list(ex.map(_one, questions))

    @staticmethod
    def _tool_lane(state: AuraState, single_fn, questions: list) -> AuraState:
        """Run a tool node once per sub-question so a tool answer no longer
        replaces the whole reply. Tool answers become the answer's prefix; the
        remaining questions continue down the pipeline."""
        remaining, parts = [], []
        extras = state.setdefault("result_extras", {})
        from pipeline.intent_planning.graph import eligible_for_tools
        for q in questions:
            if not eligible_for_tools(state, q):
                remaining.append(q)
                continue
            sub = dict(state)
            sub["original_query"] = state["query"]
            sub["query"] = q
            sub["result"] = None
            sub["normalized_calendar_query"] = None
            sub["calendar_off_topic_deferred"] = False
            sub = single_fn(sub)
            res = sub.get("result")
            if res is None:
                remaining.append(q)
                continue
            answer = (res.get("answer") or "").strip()
            if answer:
                parts.append(answer)
            merge_extras(extras, res)
            if sub.get("is_personal"):
                state["is_personal"] = True
        if not parts and not extras.get("action_required"):
            return state
        state.setdefault("prefix_parts", []).extend(parts)
        if not remaining:
            state["result"] = AuraChatGraph._with_prefix(
                state, {"answer": "", "sources": [], "is_personal_data": False}
            )
        else:
            state["questions"] = remaining
            state["standalone_query"] = " ".join(remaining)
        return state

    @staticmethod
    def _with_prefix(state: AuraState, result: dict) -> dict:
        """Prepend tool/denial fragments and carry tool-result flags."""
        parts = state.get("prefix_parts") or []
        if parts:
            result["answer"] = compose_answer(parts, result.get("answer"))
        for key, value in (state.get("result_extras") or {}).items():
            if key == "is_personal_data":
                result[key] = bool(result.get(key)) or bool(value)
            elif value and key not in result:
                result[key] = value
        return result

    @staticmethod
    def _title_hint(text):
        m = AuraChatGraph._TITLE_EXTRACT_RE.search(text or "")
        return m.group(1).strip() if m else None

    # Fix C (source_match_analysis Root Cause 4): an explicit document title in
    # 'According to \'Title\'' phrasing is injected as a retrieval hint so the
    # exact-title document is boosted to the top of the candidate pool.
    _TITLE_EXTRACT_RE = re.compile(
        r"according\s+to\s+(?:the\s+document\s+)?['\"]([^'\"]+)['\"]\s*,",
        re.IGNORECASE,
    )

    @staticmethod
    def _load_previous_answer_context(state: AuraState) -> bool:
        """"Shorten/translate that": the previous reply is the source, no retrieval."""
        prev = previous_assistant_answer(state.get("history"))
        if not prev:
            return False
        state["rag_context"] = (
            "<context>\n<previous_answer>\n" + prev + "\n</previous_answer>\n</context>"
        )
        state["sources"] = []
        state["chunks"] = []
        state["retrieval_result"] = {}
        return True

    def _n_profile_fast_path(self, state: AuraState) -> AuraState:
        """Answer pure identity questions without RAG (mirrors AuraChat)."""
        from personal_query_classifier import is_pure_profile_query

        query = state["query"]
        identity = state.get("identity")
        # A compound message must reach the classifier so its other questions
        # are answered; the fast path would reply to the profile part only.
        if (
            not identity
            or len(state.get("questions") or []) > 1
            or not is_pure_profile_query(query)
        ):
            return state
        role = getattr(identity, "role", None)
        if role in (None, "guest"):
            return state

        is_faculty = str(role).startswith("faculty") or str(role) in ("dean", "registrar")
        default_name = "Faculty member" if is_faculty else "Student"
        name = getattr(identity, "full_name", None) or default_name
        roll = getattr(identity, "roll_number", None) or getattr(identity, "erp_id", "N/A")
        branch = (
            getattr(identity, "dept", None)
            or getattr(identity, "branch", None)
            or "your department"
        )
        email = getattr(identity, "email", None) or (
            f"{str(roll).lower()}@dau.ac.in" if roll and roll != "N/A" else None
        )

        q_lower = query.lower()

        if is_faculty:
            # Faculty identity has no roll number/programme/semester — use
            # employee-appropriate labels instead of the student fast-path copy.
            if "name" in q_lower or "who am i" in q_lower:
                ans = f"You are **{name}** (Employee ID: `{roll}`)."
            elif "roll" in q_lower or "id" in q_lower or "employee" in q_lower:
                ans = f"Your employee ID is `{roll}`."
            elif "email" in q_lower:
                ans = f"Your official university email is `{email}`." if email else (
                    f"Your employee ID is `{roll}`; use `{str(roll).lower()}@dau.ac.in` if that is your institutional mailbox."
                )
            elif "branch" in q_lower or "dept" in q_lower or "department" in q_lower:
                ans = f"You are in the **{branch}** department."
            else:
                ans = (
                    f"You are **{name}** (Employee ID: `{roll}`), a faculty member in the "
                    f"**{branch}** department."
                )
            state["result"] = {"answer": ans, "sources": [], "is_personal_data": True, "is_guardrail": True}
            state["is_guardrail"] = True
            return state

        scope = state.get("academic_scope")
        prog = (
            (getattr(scope, "programme_id", None) if scope else None)
            or getattr(identity, "program", None)
            or getattr(identity, "programme", None)
            or "your programme"
        )
        branch = (
            branch
            or (getattr(scope, "department_id", None) if scope else None)
            or "your department"
        )
        sem = (
            getattr(identity, "current_sem", None)
            or (getattr(scope, "current_semester", None) if scope else None)
        )

        if "name" in q_lower or "who am i" in q_lower:
            ans = f"You are **{name}** (Roll Number: `{roll}`)."
        elif "roll" in q_lower or ("id" in q_lower and "student" in q_lower):
            ans = f"Your roll number is `{roll}`."
        elif "email" in q_lower:
            ans = f"Your official university email is `{email}`." if email else (
                f"Your roll number is `{roll}`; use `{str(roll).lower()}@dau.ac.in` if that is your institutional mailbox."
            )
        elif "branch" in q_lower or "dept" in q_lower:
            ans = f"You are in the **{branch}** department."
        elif "semester" in q_lower:
            if sem is not None:
                ans = f"You are currently in **Semester {sem}** of the {prog} program."
            else:
                ans = f"You are enrolled in the **{prog}** program ({branch})."
        else:
            sem_bit = f"**Semester {sem}** of " if sem is not None else ""
            ans = (
                f"You are **{name}** (Roll Number: `{roll}`), currently enrolled in "
                f"{sem_bit}the **{prog}** program in the **{branch}** department."
            )
        state["result"] = {"answer": ans, "sources": [], "is_personal_data": True, "is_guardrail": True}
        state["is_guardrail"] = True
        AuraChatGraph._sanitize_short_circuit_result(state)
        return state

    @staticmethod
    def _tool_role(identity, request_context) -> Optional[str]:
        role = getattr(identity, "role", None)
        if role in ("student", "faculty"):
            return role
        # Broad JWT role is student|faculty|admin; map elevated faculty
        # effective roles if present on request_context.
        effective = getattr(request_context, "effective_role", None) or ""
        if effective.startswith("faculty") or effective in (
            "dean_faculty", "dean_academic", "dean_students", "superadmin",
        ):
            return "faculty"
        if effective == "student":
            return "student"
        return None

    def _n_timetable_read(self, state: AuraState) -> AuraState:
        from pipeline.intent_planning.graph import eligible_for_tools
        if not eligible_for_tools(state):
            return state
        questions = [q for q in (state.get("questions") or []) if q]
        if state.get("execution_handoff"):
            from pipeline.execution_handoff.graph import eligible
            operations = eligible(state, ("timetable_read", "personal_data"))
            if len(questions) == 1 and len(operations) == 1 and _is_phase2_calendar_query(operations[0].query):
                from pipeline.model_call_budget import allow_tool_workflow
                from pipeline.timetable.planner_orchestrator import run_phase2_calendar_turn
                allow_tool_workflow()
                operation = operations[0]
                identity = state["identity"]
                state["result"] = run_phase2_calendar_turn(
                    operation.query, _build_tool_identity_payload(identity, role=str(identity.role)),
                    raw_query=operation.query, thread_id=state.get("thread_id"),
                    status_callback=state.get("on_status"), handoff_mode="read",
                )
                state["result"] = AuraChatGraph._with_prefix(state, state["result"])
                return state
        if len(questions) > 1:
            from pipeline.execution_handoff.graph import eligible
            valid = {op.query for op in eligible(state, ("timetable_read",))}
            handoff = state.get("execution_handoff")
            return AuraChatGraph._tool_lane(
                state, lambda sub: (AuraChatGraph._timetable_read_single(self, sub)
                                    if handoff is None or sub["query"] in valid else sub), questions
            )
        state = AuraChatGraph._timetable_read_single(self, state)
        if state.get("result") is not None:
            AuraChatGraph._sanitize_short_circuit_result(state)
            return state
        # "what about tomorrow?" after a timetable answer only becomes a
        # timetable question once resolved. Read-only, so the resolved text is
        # safe here (unlike writes, which stay on the user's exact words).
        resolved = state.get("standalone_query")
        if (
            state.get("standalone_resolved")
            and resolved
            and resolved != state["query"]
            and not AuraChatGraph._is_personal_action_turn(
                state["query"], AuraChatGraph._personal_history(state)
            )
        ):
            sub = dict(state)
            sub["query"] = resolved
            sub["result"] = None
            sub["normalized_calendar_query"] = None
            sub = AuraChatGraph._timetable_read_single(self, sub)
            if sub.get("result") is not None:
                state["result"] = sub["result"]
                if sub.get("is_personal"):
                    state["is_personal"] = True
        return state

    def _timetable_read_single(self, state: AuraState) -> AuraState:
        # The only tool-backed read path: the requester's own timetable, or a
        # named cohort's published timetable. Everything else (clubs, faculty,
        # policies, fees, admissions) goes through grounded RAG. Decided by
        # deterministic patterns first, with semantic normalizer fallback ONLY
        # for plausible calendar/timetable candidates.
        if state.get("calendar_action") is not None:
            return state
        identity = state.get("identity")
        role = getattr(identity, "role", None) if identity else None
        query = state["query"]
        history = AuraChatGraph._personal_history(state)
        gate_query = _strip_quoted_and_disclaimed_clauses(query) or query
        privacy_block = AuraChatGraph._check_other_user_calendar_privacy(gate_query, identity)
        if privacy_block is not None:
            state["result"] = privacy_block
            state["is_guardrail"] = True
            return state
        if _CONTRADICTORY_SYNC_NEGATION_RE.search(gate_query):
            state["result"] = {
                "answer": (
                    "No changes or calendar sync were performed because your message contains conflicting "
                    "instructions (to proceed/sync and not to proceed/sync). Please clarify clearly whether "
                    "you want to proceed or cancel."
                ),
                "sources": [],
                "is_personal_data": role not in (None, "guest"),
                "needs_clarification": True,
            }
            return state
        invalid_date_msg = _detect_invalid_calendar_date(gate_query)
        if invalid_date_msg:
            state["result"] = {
                "answer": invalid_date_msg,
                "sources": [],
                "is_personal_data": role not in (None, "guest"),
                "needs_clarification": True,
            }
            return state
        if _CONFIRM_AND_DISCONNECT_RE.search(gate_query):
            return state
        if _ORPHAN_CANCEL_NEGATION_RE.fullmatch(gate_query or ""):
            if not _has_pending_confirmation_for_cancel(gate_query, identity, state.get("thread_id")):
                state["result"] = {
                    "answer": "No problem — there is no active timetable edit or calendar synchronization in progress, so nothing was changed.",
                    "sources": [],
                    "is_personal_data": role not in (None, "guest"),
                }
                return state

        # Calendar actions, Phase 2 planning workflows, and timetable edits belong to _n_personal_tools.
        if (
            role in ("student", "faculty")
            and (
                _is_phase2_calendar_query(gate_query, history)
                or _has_pending_phase2_task_for_turn(gate_query, identity, state.get("thread_id"))
            )
        ):
            return state
        if role == "student" and (
            _is_calendar_workflow_turn(gate_query, history)
            or _is_timetable_edit_intent(gate_query)
            or _is_timetable_edit_confirmation(gate_query, history)
        ):
            return state

        if not identity or role in (None, "guest"):
            # Preserve deterministic guest handoff to _n_personal_tools without LLM calls.
            if (
                is_own_timetable_query(gate_query)
                or is_own_timetable_followup(gate_query, history)
                or is_cohort_timetable_query(gate_query)
                or _is_phase2_calendar_query(gate_query, history)
                or _is_calendar_workflow_turn(gate_query, history)
                or _is_timetable_edit_intent(gate_query)
            ):
                return state
            if not is_calendar_or_timetable_candidate(
                gate_query,
                history=history,
                folder_plan=state.get("folder_plan"),
            ):
                return state
            from pipeline.model_call_budget import allow_tool_workflow
            allow_tool_workflow()
            norm = AuraChatGraph._normalize_calendar_turn_if_candidate(self, state)
            if norm is None or norm.degraded or norm.domain == "non_calendar":
                AuraChatGraph._restore_deferred_off_topic(state)
                return state
            if norm.intent == NormalizedIntentType.UNKNOWN_INTENT:
                if norm.reason in UNSUPPORTED_CALENDAR_REASONS:
                    state["result"] = AuraChatGraph._unsupported_calendar_result(norm.reason)
                    return state
                if (state.get("folder_plan") or {}).get("intent") in {"timetable", "personal"} or norm.domain in ("calendar", "timetable", "both"):
                    if (norm.clarification_question or "").strip():
                        state["result"] = {
                            "answer": norm.clarification_question.strip(),
                            "sources": [],
                            "is_personal_data": False,
                            "needs_clarification": True,
                        }
                        return state
                    if (norm.reason or "").strip() and norm.reason.strip().lower() not in ("non_calendar", "unrelated", "unknown", "none"):
                        state["result"] = {
                            "answer": AuraChatGraph._format_unsupported_reason(norm.reason),
                            "sources": [],
                            "is_personal_data": False,
                            "timetable_changed": False,
                            "is_refusal": True,
                        }
                        return state
                AuraChatGraph._restore_deferred_off_topic(state)
                return state
            if norm.intent == NormalizedIntentType.NEEDS_CLARIFICATION or norm.needs_clarification:
                if role == "guest" and norm.domain in ("calendar", "timetable", "both"):
                    return state
                state["result"] = {
                    "answer": norm.clarification_question or "Could you clarify what you'd like help with regarding your timetable or calendar?",
                    "sources": [],
                    "is_personal_data": False,
                    "needs_clarification": True,
                }
                return state
            return state

        used_normalizer = False
        norm = None
        eff_query = gate_query if gate_query != query else query
        original_query = state.get("original_query")
        orig_eff = (_strip_quoted_and_disclaimed_clauses(original_query) or original_query) if original_query else None
        is_compound_own_tt = bool(
            orig_eff
            and is_own_timetable_query(orig_eff)
            and not is_cohort_timetable_query(orig_eff)
            and re.search(
                r"\bmy\s+(?:time\s*table|schedule|class(?:es)?|lectures?|labs?|tutorials?)\b",
                gate_query,
                re.IGNORECASE,
            )
        )
        if (
            is_own_timetable_query(gate_query)
            or is_own_timetable_followup(gate_query, history)
            or is_compound_own_tt
        ):
            tool_scope = SCOPE_PERSONAL
        elif is_cohort_timetable_query(gate_query):
            tool_scope = SCOPE_PUBLIC_TIMETABLE
        else:
            if not is_calendar_or_timetable_candidate(
                gate_query,
                history=history,
                folder_plan=state.get("folder_plan"),
            ):
                return state
            from pipeline.model_call_budget import allow_tool_workflow
            allow_tool_workflow()
            norm = AuraChatGraph._normalize_calendar_turn_if_candidate(self, state)
            if norm is None or norm.degraded or norm.domain == "non_calendar":
                AuraChatGraph._restore_deferred_off_topic(state)
                return state
            if norm.intent == NormalizedIntentType.UNKNOWN_INTENT:
                if norm.reason in UNSUPPORTED_CALENDAR_REASONS:
                    state["result"] = AuraChatGraph._unsupported_calendar_result(norm.reason)
                    return state
                if (state.get("folder_plan") or {}).get("intent") in {"timetable", "personal"} or norm.domain in ("calendar", "timetable", "both"):
                    if (norm.clarification_question or "").strip():
                        state["result"] = {
                            "answer": norm.clarification_question.strip(),
                            "sources": [],
                            "is_personal_data": True,
                            "needs_clarification": True,
                        }
                        return state
                    if (norm.reason or "").strip() and norm.reason.strip().lower() not in ("non_calendar", "unrelated", "unknown", "none"):
                        state["result"] = {
                            "answer": AuraChatGraph._format_unsupported_reason(norm.reason),
                            "sources": [],
                            "is_personal_data": True,
                            "timetable_changed": False,
                            "is_refusal": True,
                        }
                        return state
                AuraChatGraph._restore_deferred_off_topic(state)
                return state
            if norm.intent == NormalizedIntentType.NEEDS_CLARIFICATION or (
                norm.needs_clarification
                and norm.intent not in (
                    NormalizedIntentType.CONNECT_CALENDAR,
                    NormalizedIntentType.UNSYNC_TIMETABLE,
                )
            ):
                state["result"] = {
                    "answer": norm.clarification_question or "Could you clarify what you'd like me to do with your timetable or calendar?",
                    "sources": [],
                    "is_personal_data": True,
                    "needs_clarification": True,
                }
                return state
            if norm.intent in (NormalizedIntentType.GET_MY_SCHEDULE, NormalizedIntentType.GET_NEXT_CLASS):
                tool_scope = SCOPE_PERSONAL
                eff_query = norm.normalized_query or gate_query
                used_normalizer = True
            elif norm.intent == NormalizedIntentType.GET_COHORT_TIMETABLE:
                tool_scope = SCOPE_PUBLIC_TIMETABLE
                eff_query = norm.normalized_query or gate_query
                used_normalizer = True
            else:
                # Phase 1-4 write/planning/booking/sync operation -> hand off to _n_personal_tools.
                return state

        request_context = state.get("request_context")
        tool_role_fn = getattr(self, "_tool_role", AuraChatGraph._tool_role)
        tool_role = tool_role_fn(identity, request_context)
        if tool_role is None:
            if used_normalizer:
                AuraChatGraph._restore_deferred_off_topic(state)
            return state

        agent = getattr(self, "timetable_agent", None)
        if agent is None:
            if used_normalizer:
                AuraChatGraph._restore_deferred_off_topic(state)
            return state

        identity_payload = _build_tool_identity_payload(identity, role=tool_role)
        try:
            with track_segment("timetable_agent_time"):
                result = AuraChatGraph._call_timetable_agent_run(
                    agent,
                    use_norm=used_normalizer,
                    eff_query=eff_query,
                    raw_query=query,
                    norm=norm,
                    identity=identity_payload,
                    history=history,
                    request_context=request_context,
                    tool_scope=tool_scope,
                    **({"handoff_mode": "read"} if state.get("execution_handoff") else {}),
                )
        except Exception as exc:
            log_soft_failure(
                "AURA-GRAPH-003",
                "timetable_agent",
                exc=exc,
                degraded_to="transient_error" if tool_scope == SCOPE_PERSONAL else "public_rag",
            )
            if tool_scope == SCOPE_PERSONAL:
                err_str = str(exc).lower()
                is_rate_or_net = any(k in err_str for k in ("429", "rate limit", "timeout", "timed out", "connection", "exhausted"))
                state["result"] = {
                    "answer": (
                        "I'm experiencing temporary high demand reaching the AI service right now, "
                        "so I couldn't format your timetable response. Please try again in a few seconds "
                        "(or check the Dashboard tab for your live schedule)."
                    ),
                    "sources": [],
                    "is_personal_data": True,
                    "status": "failed",
                    "failure_stage": "vllm_timeout" if is_rate_or_net else "generation_error",
                    "failure_reason": type(exc).__name__,
                }
            elif used_normalizer:
                AuraChatGraph._restore_deferred_off_topic(state)
            return state

        answer = (result.get("answer") or "").strip()
        # Only a tool-backed answer is shown. A published cohort timetable that
        # the tool could not load may still exist as an ingested document, so
        # that case falls through to RAG.
        if not result.get("used_tools") or not answer:
            if (
                tool_scope == SCOPE_PERSONAL
                and answer
                and bool(result.get("needs_clarification") or result.get("is_refusal"))
            ):
                state["result"] = {
                    "answer": answer,
                    "sources": [],
                    "is_personal_data": True,
                    "needs_clarification": bool(result.get("needs_clarification")),
                    "is_refusal": bool(result.get("is_refusal")),
                }
                state["is_personal"] = True
                return state
            if used_normalizer:
                AuraChatGraph._restore_deferred_off_topic(state)
            return state
        if tool_scope == SCOPE_PUBLIC_TIMETABLE and not result.get("tool_succeeded"):
            if used_normalizer:
                AuraChatGraph._restore_deferred_off_topic(state)
            return state

        state["result"] = {
            "answer": answer,
            "sources": [],
            "is_personal_data": tool_scope == SCOPE_PERSONAL,
        }
        if result.get("timetable_changed"):
            state["result"]["timetable_changed"] = True
        if tool_scope == SCOPE_PERSONAL:
            state["is_personal"] = True
        return state

    def _n_personal_tools(self, state: AuraState) -> AuraState:
        from pipeline.intent_planning.graph import eligible_for_tools
        if state.get("execution_handoff"):
            from pipeline.execution_handoff.graph import eligible
            from pipeline.execution_handoff.schemas import OperationType
            from pipeline.model_call_budget import allow_tool_workflow
            from pipeline.timetable.planner_orchestrator import run_phase2_calendar_turn

            operations = eligible(state, ("personal_tools",))
            if len(operations) != 1:
                from pipeline.intent_planning.graph import clarify
                return clarify(state, "multiple_calendar_operations")
            operation = operations[0]
            identity = state["identity"]
            if operation.operation_type is OperationType.PROPOSAL and any(
                a.action in {"connect", "disconnect", "link"} for a in operation.arguments
            ):
                state["result"] = {
                    "answer": "Manage your Google Calendar connection in [Calendar Settings](/settings/calendar).",
                    "sources": [], "is_personal_data": True,
                }
                return state
            allow_tool_workflow()
            state["result"] = run_phase2_calendar_turn(
                operation.query, _build_tool_identity_payload(identity, role=str(identity.role)), raw_query=operation.query,
                thread_id=state.get("thread_id"),
                calendar_action=operation.confirmation.card() if operation.confirmation else None,
                status_callback=state.get("on_status"),
                handoff_mode="bound" if operation.confirmation else "proposal",
            )
            state["result"] = AuraChatGraph._with_prefix(state, state["result"])
            return state
        if not eligible_for_tools(state):
            return state
        questions = [q for q in (state.get("questions") or []) if q]
        if len(questions) > 1:
            # Double gate: the user's own message must carry the action signal,
            # so an LLM-derived sub-question can never create a write request.
            if not (
                state.get("calendar_action") is not None
                or _has_pending_phase2_task_for_turn(
                    state["query"], state.get("identity"), state.get("thread_id")
                )
                or AuraChatGraph._has_personal_action_signal(
                    state["query"], AuraChatGraph._personal_history(state)
                )
            ):
                AuraChatGraph._restore_deferred_off_topic(state)
                return state
            out = AuraChatGraph._tool_lane(
                state, lambda s: AuraChatGraph._personal_tools_single(self, s), questions
            )
            if out.get("result") is None:
                AuraChatGraph._restore_deferred_off_topic(out)
            return out
        state = AuraChatGraph._personal_tools_single(self, state)
        if state.get("result") is not None:
            state["result"] = AuraChatGraph._with_prefix(state, state["result"])
            AuraChatGraph._sanitize_short_circuit_result(state)
        else:
            AuraChatGraph._restore_deferred_off_topic(state)
        return state

    def _personal_tools_single(self, state: AuraState) -> AuraState:
        out = AuraChatGraph._personal_tools_single_impl(self, state)
        if out.get("result") is None:
            AuraChatGraph._restore_deferred_off_topic(out)
        return out

    def _personal_tools_single_impl(self, state: AuraState) -> AuraState:
        # Signed-in students reach personal timetable writes and Google Calendar
        # actions here; guests get sign-in guidance. The actions scope exposes
        # only the student's timetable + calendar tools, never personal records.
        original = state.get("original_query")
        if original and state["query"].strip(" ?.!,").casefold() not in original.casefold():
            return state
        raw_query = state["query"]
        history = AuraChatGraph._personal_history(state)
        identity = state.get("identity")
        gate_query = _strip_quoted_and_disclaimed_clauses(raw_query) or raw_query
        privacy_block = AuraChatGraph._check_other_user_calendar_privacy(gate_query, identity)
        if privacy_block is not None:
            state["result"] = privacy_block
            state["is_guardrail"] = True
            return state
        if _CONTRADICTORY_SYNC_NEGATION_RE.search(gate_query):
            state["result"] = {
                "answer": (
                    "No changes or calendar sync were performed because your message contains conflicting "
                    "instructions (to proceed/sync and not to proceed/sync). Please clarify clearly whether "
                    "you want to proceed or cancel."
                ),
                "sources": [],
                "is_personal_data": True,
                "needs_clarification": True,
            }
            return state
        if _CONFIRM_AND_DISCONNECT_RE.search(gate_query):
            has_pending = _has_pending_confirmation_for_cancel(
                gate_query, identity, state.get("thread_id")
            )
            ans = (
                "I cannot both confirm a pending action and disconnect your Google Calendar in one step. "
                "Please say whether you want to confirm or cancel the pending action, or disconnect Google Calendar in Calendar Settings (`/settings/calendar`)."
                if has_pending
                else "I cannot both confirm an action and disconnect your Google Calendar in one step. There is no verified pending action to confirm right now. Would you like instructions to disconnect your Google Calendar in Calendar Settings (`/settings/calendar`)?"
            )
            state["result"] = {
                "answer": ans,
                "sources": [],
                "is_personal_data": True,
                "needs_clarification": True,
            }
            return state
        if _ORPHAN_CANCEL_NEGATION_RE.fullmatch(gate_query or ""):
            if not _has_pending_confirmation_for_cancel(gate_query, identity, state.get("thread_id")):
                state["result"] = {
                    "answer": "No problem — there is no active timetable edit or calendar synchronization in progress, so nothing was changed.",
                    "sources": [],
                    "is_personal_data": True,
                }
                return state
        is_phase2_turn = _should_route_to_phase2(
            query=gate_query,
            identity=identity,
            history=history,
            thread_id=state.get("thread_id"),
            calendar_action=state.get("calendar_action"),
        )
        required_calendar_tool = _required_calendar_tool(gate_query, history)
        is_connect_intent = _is_calendar_connect_intent(gate_query)
        is_disconnect_intent = _is_calendar_disconnect_intent(gate_query)
        is_unsync_intent = _is_calendar_unsync_intent(gate_query, history)
        is_timetable_edit = _is_timetable_edit_intent(gate_query)
        is_timetable_confirmation = _is_timetable_edit_confirmation(
            gate_query, history
        )
        is_calendar_action = bool(
            required_calendar_tool or is_connect_intent or is_disconnect_intent or is_unsync_intent
        )
        is_personal_action = bool(
            is_calendar_action or is_timetable_edit or is_timetable_confirmation
        )
        has_sync_intent = _is_calendar_sync_intent(gate_query)
        role = getattr(identity, "role", None)
        is_bare_sync_it = bool(
            role == "student"
            and not is_phase2_turn
            and re.fullmatch(
                r"\s*(?:can\s+you\s+|please\s+)?sync\s+it\s*[.?!]*\s*",
                gate_query or "",
                re.IGNORECASE,
            )
            and not required_calendar_tool
        )
        det_matched = bool(
            is_phase2_turn
            or is_personal_action
            or is_bare_sync_it
            or (
                role == "guest"
                and (is_own_timetable_query(gate_query) or is_own_timetable_followup(gate_query, history))
            )
        )

        use_norm = False
        norm = None
        is_phase4_norm = False
        if not det_matched:
            norm = state.get("normalized_calendar_query")
            if norm is None and is_calendar_or_timetable_candidate(
                gate_query,
                history=history,
                folder_plan=state.get("folder_plan"),
            ):
                from pipeline.model_call_budget import allow_tool_workflow
                allow_tool_workflow()
                norm = AuraChatGraph._normalize_calendar_turn_if_candidate(self, state)

            if norm is not None:
                if norm.degraded or norm.domain == "non_calendar":
                    if not has_sync_intent:
                        return state
                    norm = None
                else:
                    norm_intent = norm.intent
                    if norm_intent == NormalizedIntentType.UNKNOWN_INTENT:
                        if norm.reason in UNSUPPORTED_CALENDAR_REASONS:
                            state["result"] = AuraChatGraph._unsupported_calendar_result(norm.reason)
                            return state
                        if (
                            (state.get("folder_plan") or {}).get("intent") in {"timetable", "personal"}
                            or norm.domain in ("calendar", "timetable", "both")
                            or is_calendar_or_timetable_candidate(gate_query, history=history, folder_plan=state.get("folder_plan"))
                        ):
                            if (norm.clarification_question or "").strip():
                                state["result"] = {
                                    "answer": norm.clarification_question.strip(),
                                    "sources": [],
                                    "is_personal_data": role not in (None, "guest"),
                                    "needs_clarification": True,
                                }
                                return state
                            if (norm.reason or "").strip() and norm.reason.strip().lower() not in ("non_calendar", "unrelated", "unknown", "none"):
                                state["result"] = {
                                    "answer": AuraChatGraph._format_unsupported_reason(norm.reason),
                                    "sources": [],
                                    "is_personal_data": role not in (None, "guest"),
                                    "timetable_changed": False,
                                    "is_refusal": True,
                                }
                                return state
                        return state

                    if role == "guest" and (
                        norm.domain in ("calendar", "timetable", "both")
                        or norm_intent in (NormalizedIntentType.GET_MY_SCHEDULE, NormalizedIntentType.GET_NEXT_CLASS)
                    ):
                        state["result"] = {
                            "answer": (
                                "Sign in with your DAU student account (@dau.ac.in Google account) first, then ask me "
                                "again to view or manage your personal timetable and calendar."
                            ),
                            "sources": [],
                            "is_personal_data": False,
                            "status": "failed",
                            "failure_stage": "guest_gate",
                            "failure_reason": "GUEST_PERSONAL_ACCESS_DENIED",
                        }
                        return state

                    if norm_intent == NormalizedIntentType.NEEDS_CLARIFICATION or (
                        norm.needs_clarification
                        and norm_intent not in (
                            NormalizedIntentType.CONNECT_CALENDAR,
                            NormalizedIntentType.UNSYNC_TIMETABLE,
                        )
                    ):
                        state["result"] = {
                            "answer": norm.clarification_question or "Could you clarify what you'd like me to do with your timetable or calendar?",
                            "sources": [],
                            "is_personal_data": True,
                            "needs_clarification": True,
                        }
                        return state

                    if norm_intent == NormalizedIntentType.CONNECT_CALENDAR:
                        is_connect_intent = True
                        is_calendar_action = True
                        is_personal_action = True
                        use_norm = True
                    elif norm_intent == NormalizedIntentType.UNSYNC_TIMETABLE:
                        is_unsync_intent = True
                        is_calendar_action = True
                        is_personal_action = True
                        use_norm = True
                    elif norm_intent == NormalizedIntentType.CALENDAR_STATUS:
                        required_calendar_tool = "calendar_status"
                        is_calendar_action = True
                        is_personal_action = True
                        use_norm = True
                    elif norm_intent == NormalizedIntentType.SYNC_TIMETABLE:
                        required_calendar_tool = "sync_timetable_to_calendar"
                        is_calendar_action = True
                        is_personal_action = True
                        use_norm = True
                    elif norm_intent in (
                        NormalizedIntentType.UPDATE_TIMETABLE,
                        NormalizedIntentType.UNDO_TIMETABLE_CHANGE,
                        NormalizedIntentType.MANAGE_ELECTIVES,
                        NormalizedIntentType.SET_COHORT,
                    ):
                        is_timetable_edit = True
                        is_personal_action = True
                        use_norm = True
                    elif norm_intent == NormalizedIntentType.GET_COHORT_TIMETABLE:
                        return state
                    elif norm_intent in (
                        NormalizedIntentType.GET_MY_SCHEDULE,
                        NormalizedIntentType.GET_NEXT_CLASS,
                    ):
                        is_phase2_turn = True
                        use_norm = True
                    else:
                        is_phase2_turn = True
                        use_norm = True
                        if norm_intent in (
                            NormalizedIntentType.FIND_FACULTY_AVAILABILITY,
                            NormalizedIntentType.BOOK_APPOINTMENT,
                            NormalizedIntentType.FIND_COMMON_SLOTS,
                            NormalizedIntentType.SCHEDULE_GROUP_MEETING,
                            NormalizedIntentType.MANAGE_APPOINTMENT,
                            NormalizedIntentType.MANAGE_FACULTY_AVAILABILITY,
                            NormalizedIntentType.LIST_SHARED_EVENTS,
                            NormalizedIntentType.CREATE_SHARED_EVENT,
                        ):
                            is_phase4_norm = True

        if not is_phase2_turn and is_calendar_action and not calendar_sync_enabled():
            state["result"] = {"answer": CALENDAR_UNAVAILABLE, "sources": [], "is_personal_data": False}
            return state

        if role == "guest" and (
            is_personal_action
            or is_phase2_turn
            or is_own_timetable_query(gate_query)
            or is_own_timetable_followup(gate_query, history)
        ):
            state["result"] = {
                "answer": (
                    "Sign in with your DAU student account (@dau.ac.in Google account) first, then ask me "
                    "again to view or manage your personal timetable and calendar."
                ),
                "sources": [],
                "is_personal_data": False,
                "status": "failed",
                "failure_stage": "guest_gate",
                "failure_reason": "GUEST_PERSONAL_ACCESS_DENIED",
            }
            return state

        if is_bare_sync_it:
            state["result"] = {
                "answer": (
                    "What would you like me to sync to Google Calendar? You can ask me to "
                    "sync your class timetable (`Sync my timetable to Google Calendar`), or "
                    "connect your Google Calendar first under Settings -> Calendar."
                ),
                "sources": [],
                "is_personal_data": True,
            }
            return state

        is_phase4_explicit = bool(
            is_phase2_turn
            and (
                is_phase4_norm
                or isinstance(state.get("calendar_action"), dict)
                or re.search(
                    r"\b(?:prof\.?|professor|dr\.?|faculty|office\s+hours?|appointment|booking|common\s+(?:free\s+)?slots?|shared\s+events?|group\s+meeting|policies|policy|rules|bkg_[a-zA-Z0-9_-]+)\b",
                    raw_query or "",
                    re.IGNORECASE,
                )
            )
        )
        if not identity or (
            role != "student"
            and not (role == "faculty" and is_phase2_turn)
            and not (role == "admin" and is_phase4_explicit)
        ):
            return state
        if (
            not is_phase2_turn
            and not (not use_norm and has_sync_intent)
            and not is_connect_intent
            and not is_disconnect_intent
            and not is_unsync_intent
            and not required_calendar_tool
            and not is_timetable_edit
            and not is_timetable_confirmation
        ):
            return state

        if not is_phase2_turn and is_disconnect_intent:
            state["result"] = {
                "answer": (
                    "To disconnect your Google Calendar from AURA, open **Calendar Settings** "
                    "(`/settings/calendar`) and click **Disconnect**. If you only want to remove "
                    "AURA-synced class events while keeping your account linked, ask me to unsync your timetable."
                ),
                "sources": [],
                "is_personal_data": True,
            }
            return state

        # OAuth is initiated by the client-side connect CTA, not an MCP tool.
        # Returning it directly avoids relying on the model to infer a status
        # lookup before it can offer the student the OAuth flow.
        if not is_phase2_turn and is_connect_intent:
            connect_message = (
                "Connect your Google Calendar to sync your timetable. "
                "After you connect, I'll sync your classes automatically."
            )
            state["result"] = {
                "answer": connect_message,
                "sources": [],
                "is_personal_data": True,
                "action_required": {
                    "type": "connect_required",
                    "provider": "google_calendar",
                    "connect_path": "/settings/calendar",
                    "reason": "connect_google_calendar",
                    "message": connect_message,
                },
            }
            return state

        # Removing events is a write, so the model is never asked to delete:
        # a first-time remove/unsync request gets a deterministic confirmation
        # prompt here, and the follow-up "yes" runs unsync_timetable_from_calendar
        # via _required_calendar_tool. The prompt keeps the "remove ... Google
        # Calendar ... proceed" phrasing that the confirmation gate keys on.
        if not is_phase2_turn and is_unsync_intent and not required_calendar_tool:
            unsync_prompt = (
                "This will remove the timetable events AURA added to your "
                "Google Calendar. Confirm to proceed and I'll clear them."
            )
            state["result"] = {
                "answer": unsync_prompt,
                "sources": [],
                "is_personal_data": True,
                # Inline Confirm button (same channel as connect_required). The
                # click sends "confirm" as a normal chat message, so the regex
                # confirmation gate above stays the single write authorizer.
                "action_required": {
                    "type": "confirmation_required",
                    "provider": "google_calendar",
                    "action": "unsync_timetable",
                    "message": unsync_prompt,
                },
            }
            return state

        agent = getattr(self, "timetable_agent", None)
        if agent is None:
            return state
        identity_payload = _build_tool_identity_payload(identity, role=str(role))
        tool_scope = SCOPE_PERSONAL_ACTIONS if role == "student" else SCOPE_PERSONAL
        eff_query = (norm.normalized_query or raw_query) if (use_norm and norm is not None) else raw_query
        try:
            with track_segment("personal_tools_time"):
                result = AuraChatGraph._call_timetable_agent_run(
                    agent,
                    use_norm=use_norm,
                    eff_query=eff_query,
                    raw_query=raw_query,
                    norm=norm,
                    identity=identity_payload,
                    history=history,
                    request_context=state.get("request_context"),
                    tool_scope=tool_scope,
                    thread_id=state.get("thread_id"),
                    calendar_action=state.get("calendar_action"),
                    status_callback=state.get("on_status"),
                )
        except Exception as exc:
            # Never silently fall through to ERP personal_data boilerplate for
            # Phase 2/4 calendar or booking turns when the LLM/tool hits 429/timeout.
            log_soft_failure(
                "AURA-GRAPH-004",
                "personal_tools_orchestrator",
                exc=exc,
                degraded_to="booking_error" if is_phase4_explicit else "transient_error" if (is_phase2_turn or is_personal_action) else "personal_data",
            )
            if is_phase4_explicit or is_phase2_turn or is_personal_action:
                err_str = str(exc).lower()
                is_rate_or_net = any(k in err_str for k in ("429", "rate limit", "timeout", "timed out", "connection", "exhausted"))
                state["result"] = {
                    "answer": (
                        "I'm experiencing temporary high demand processing that calendar request. Please try again in a few seconds."
                        if is_rate_or_net
                        else "I couldn't complete that scheduling request right now. Please check the details or try again from your Calendar dashboard."
                    ),
                    "sources": [],
                    "is_personal_data": True,
                    "status": "failed",
                    "failure_stage": "vllm_timeout" if is_rate_or_net else "generation_error",
                    "failure_reason": type(exc).__name__,
                }
            return state

        # Only commit if a tool actually ran — EXCEPT when the agent returned
        # a structured clarification or refusal (`needs_clarification` /
        # `is_refusal`). Generic fallback prose ("I couldn't help.") when
        # `used_tools=False` must fall through instead of being committed.
        if not result.get("used_tools"):
            clarify_ans = (result.get("answer") or "").strip()
            if bool(result.get("needs_clarification") or result.get("is_refusal")) and clarify_ans:
                state["result"] = {
                    "answer": clarify_ans,
                    "sources": [],
                    "is_personal_data": True,
                    "needs_clarification": bool(result.get("needs_clarification")),
                    "is_refusal": bool(result.get("is_refusal")),
                }
            return state

        answer = (result.get("answer") or "").strip()
        action_required = result.get("action_required")
        if not answer and not action_required:
            return state

        out: dict = {
            "answer": answer or (action_required or {}).get("message", ""),
            "sources": result.get("sources") or [],
            "is_personal_data": True,
        }
        if action_required:
            out["action_required"] = action_required
        if result.get("timetable_changed"):
            out["timetable_changed"] = True
        state["result"] = out
        return state

    def _press_booking_button(self, query, identity, request_context, calendar_action, thread_id, on_status) -> dict | None:
        """Confirm, move or cancel the booking a button names. The words sent with it are not a request to read."""
        role = str(getattr(request_context, "effective_role", None) or getattr(identity, "role", None) or "")
        if role not in ("student", "faculty") or not getattr(identity, "erp_id", None):
            return None
        try:
            result = self.timetable_agent.run(
                query=str(query or ""),
                identity=_build_tool_identity_payload(identity, role=role),
                request_context=request_context,
                thread_id=thread_id,
                calendar_action=calendar_action,
                status_callback=on_status,
            )
        except Exception as exc:
            log_soft_failure("AURA-GRAPH-004", "booking_button", exc=exc, degraded_to="booking_error")
            return {"answer": "I couldn't change that booking just now. Please try again.", "sources": [],
                    "is_personal_data": True, "status": "failed"}
        return {
            "answer": (result.get("answer") or "").strip(), "sources": [], "is_personal_data": True,
            **{key: result[key] for key in ("action_required", "timetable_changed") if result.get(key)},
        }

    def _n_classify(self, state: AuraState) -> AuraState:
        from pipeline.intent_planning.graph import enforce_protected
        from pipeline.prechecks.calendar_precheck import is_public_calendar_document
        questions = [q for q in (state.get("questions") or []) if q]
        history = state.get("history")

        from pipeline.retrieval.academic_guidance import attendance_request
        plan = state.get("intent_plan")
        approved_math = (plan and not plan.excluded_questions and len(plan.questions) == 1
                         and plan.questions[0].route == "public_rag" and attendance_request(state["query"]))
        if approved_math or (plan and state.get("folder_plan", {}).get("intent") == "public_rag"
                             and is_public_calendar_document(state["query"])):
            state["classification"] = {"type": "PUBLIC", "target": None, "record_fields": [], "intent": "RAG"}
            state["query_type"] = "PUBLIC"
            return state

        if state.get("followup_type") == FOLLOWUP_TRANSFORM and len(questions) <= 1:
            # Reworking the previous reply: no records lookup, no retrieval.
            state["classification"] = {
                "type": "PUBLIC", "target": None, "record_fields": [], "intent": "REWORK",
            }
            state["query_type"] = "PUBLIC"
            return state

        if len(questions) <= 1:
            # The resolved question when history was applied, so a follow-up
            # like "and last semester?" is classified for what it means.
            classification = self.classifier.classify(
                state.get("standalone_query") or state["query"],
                history=state.get("selected_history", history),
            )
            classification = enforce_protected(state, state.get("standalone_query") or state["query"], classification)
            state["classification"] = classification
            state["query_type"] = classification["type"]
            return state

        request_context = state.get("request_context")
        role = request_context.effective_role if request_context else "guest"
        classifications = AuraChatGraph._classify_many(self, questions, state.get("selected_history", history))
        classifications = [enforce_protected(state, q, item) for q, item in zip(questions, classifications)]
        lanes = merge_classifications(
            questions, classifications, guest=(role == "guest"), denial_text=GENERIC_DENIAL
        )
        state["sub_classifications"] = classifications
        state["classification"] = lanes.classification
        state["query_type"] = lanes.classification["type"]
        state["questions"] = [questions[i] for i in lanes.keep]
        state["rag_questions"] = [questions[i] for i in lanes.rag]
        state.setdefault("prefix_parts", []).extend(lanes.notes)
        state["standalone_query"] = " ".join(state["questions"])
        return state

    def _n_guest_gate(self, state: AuraState) -> AuraState:
        query_type = state["query_type"]
        if query_type in ("PERSONAL", "MIXED", "AGGREGATE"):
            request_context = state.get("request_context")
            user_role = request_context.effective_role if request_context else "guest"
            if user_role == "guest":
                state["result"] = AuraChatGraph._with_prefix(state, {
                    "answer": GENERIC_DENIAL,
                    "sources": [],
                    "is_personal_data": False,
                    "is_guardrail": True,
                    "status": "failed",
                    "failure_stage": "guest_gate",
                    "failure_reason": "GUEST_PERSONAL_ACCESS_DENIED",
                })
                state["is_guardrail"] = True
        return state

    def _n_strict_guardrail(self, state: AuraState) -> AuraState:
        query_type = state["query_type"]
        identity = state.get("identity")
        if query_type in ("PERSONAL", "MIXED", "AGGREGATE") and identity:
            # Reuse the safety node's verdict for the same query: a second
            # classifier call costs latency and can disagree with the first.
            # No verdict (skipped or unreachable) → ask again, failing closed.
            verdict = state.get("safety_verdict")
            if verdict is not None:
                is_safe_strict = verdict is not Verdict.UNSAFE
            else:
                with track_segment("guardrail_time"):
                    is_safe_strict = self.guardrail.is_safe_strict(state["query"])
            if not is_safe_strict:
                state["result"] = AuraChatGraph._with_prefix(state, {
                    "answer": SAFETY_DENIAL_RESPONSE,
                    "sources": [],
                    "is_personal_data": False,
                    "is_guardrail": True,
                    "status": "flagged",
                    "failure_stage": "strict_guardrail",
                    "failure_reason": "STRICT_GUARDRAIL_BLOCKED",
                })
                state["is_guardrail"] = True
        return state

    def _n_personal_data(self, state: AuraState) -> AuraState:
        query_type = state["query_type"]
        identity = state.get("identity")
        state.setdefault("is_personal", False)

        if query_type not in ("PERSONAL", "MIXED", "AGGREGATE") or not identity:
            return state

        # AURA has no connection to student records. Grades, attendance, CGPA,
        # fees, another person's records and class aggregates get a fixed
        # reply instead of an answer generated from nothing. MIXED queries
        # still get the public half from RAG.
        # Timetable/calendar turns must NEVER fall through to ERP boilerplate.
        q_raw = state.get("query") or ""
        q_eff = _strip_quoted_and_disclaimed_clauses(q_raw) or q_raw
        q_hist = state.get("history") or []
        folder_intent = (state.get("folder_plan") or {}).get("intent")
        has_erp_record_kw = bool(
            re.search(
                r"\b(?:cgpa|cpi|grades?|marks|attendance|fee\s+dues|fees|transcripts?|"
                r"scholarship\s+status|disciplinary\s+record|home\s+address|personal\s+phone|mobile\s+number)\b",
                q_raw,
                re.IGNORECASE,
            )
        )
        is_tt_cal_turn = bool(
            not has_erp_record_kw
            and (
                AuraChatGraph._is_personal_action_turn(q_eff, q_hist)
                or AuraChatGraph._has_personal_action_signal(q_eff, q_hist)
                or is_own_timetable_query(q_eff)
                or is_own_timetable_followup(q_eff, q_hist)
                or (
                    folder_intent in {"timetable", "personal"}
                    and (
                        is_calendar_or_timetable_candidate(
                            q_eff, history=q_hist, folder_plan=state.get("folder_plan")
                        )
                        or _has_recent_schedule_context(q_hist, limit=8)
                    )
                )
            )
        )

        classification = state["classification"]
        target = classification.get("target")
        about_someone_else = target not in (None, "self", identity.erp_id)
        if is_tt_cal_turn and not (query_type == "MIXED" and state.get("rag_questions")):
            norm = state.get("normalized_calendar_query")
            if state.get("prefix_parts"):
                state["result"] = AuraChatGraph._with_prefix(
                    state,
                    {
                        "answer": (
                            "I couldn't complete the remaining calendar action automatically — "
                            "please specify the exact action or class details you'd like to update."
                        ),
                        "sources": [],
                        "is_personal_data": True,
                        "needs_clarification": True,
                    },
                )
                return state
            if norm is not None:
                norm_reason = (getattr(norm, "reason", None) or "").strip()
                norm_clarify = (getattr(norm, "clarification_question", None) or "").strip()
                if norm_reason in UNSUPPORTED_CALENDAR_REASONS:
                    state["result"] = AuraChatGraph._unsupported_calendar_result(norm_reason)
                    return state
                if norm_clarify:
                    state["result"] = {
                        "answer": norm_clarify,
                        "sources": [],
                        "is_personal_data": True,
                        "needs_clarification": True,
                    }
                    return state
                if norm_reason and norm_reason.lower() not in ("non_calendar", "unrelated", "unknown", "none"):
                    state["result"] = {
                        "answer": AuraChatGraph._format_unsupported_reason(norm_reason),
                        "sources": [],
                        "is_personal_data": True,
                        "timetable_changed": False,
                        "is_refusal": True,
                    }
                    return state
            state["result"] = {
                "answer": (
                    "Could you clarify what you'd like me to do with your timetable or Google Calendar "
                    "(for example, which class, day, or action you mean)?"
                ),
                "sources": [],
                "is_personal_data": True,
                "needs_clarification": True,
            }
            return state

        if classification.get("record_fields") or about_someone_else or query_type == "AGGREGATE":
            if query_type == "MIXED":
                if not is_tt_cal_turn:
                    state.setdefault("prefix_parts", []).append(PERSONAL_RECORDS_UNAVAILABLE_RESPONSE)
                return state
            state["result"] = AuraChatGraph._with_prefix(state, {
                "answer": PERSONAL_RECORDS_UNAVAILABLE_RESPONSE,
                "sources": [],
                "is_personal_data": True,
                "is_guardrail": True,
            })
            state["is_guardrail"] = True
            return state

        state["is_personal"] = True
        return state

    def _n_public_rag(self, state: AuraState, *, node17_dispatch: bool = True) -> AuraState:
        query_type = state["query_type"]
        state.setdefault("rag_context", "")
        state.setdefault("sources", [])

        plan = state.get("intent_plan")
        if plan and query_type in ("PUBLIC", "MIXED", "AGGREGATE") and state.get("followup_type") != FOLLOWUP_TRANSFORM:
            public = {q.standalone_query for q in plan.questions if q.route == "public_rag"}
            candidates = state.get("rag_questions") or state.get("questions") or []
            state["rag_questions"] = [q for q in candidates if q in public]
            if not state["rag_questions"]:
                return state
        if (state.get("pulse_lookup") and pulse_enabled()
                and (state.get("execution_handoff") or state.get("public_search"))):
            from pipeline.campus_pulse import rankings, professor_feedback, course_feedback
            providers = {"rankings": rankings, "professor": professor_feedback, "course": course_feedback}
            if provider := providers.get(state["pulse_lookup"]):
                state["result"] = provider.lookup(state) or {
                    "answer": "Please specify which published Campus Pulse feedback you want to see.",
                    "sources": [],
                }
                return state
        approved = bool(plan and not plan.excluded_questions) or bool(state.get("public_search"))
        # The legacy planner validates each route without setting folder_plan.
        legacy_public = (not state.get("folder_plan") and plan and plan.questions
                         and all(q.route == "public_rag" for q in plan.questions))
        if approved and ((state.get("folder_plan") or {}).get("intent") == "public_rag" or legacy_public):
            from pipeline.retrieval.comparisons import structured_answer
            result = structured_answer(self.pipeline, state)
            if result:
                state["result"] = result
                return state
        if state.get("calculation_only"):
            from pipeline.intent_planning.graph import clarify
            return clarify(state, "calculation_unavailable")
        if query_type not in ("PUBLIC", "MIXED", "AGGREGATE"):
            return state

        if (
            state.get("followup_type") == FOLLOWUP_TRANSFORM
            and AuraChatGraph._load_previous_answer_context(state)
        ):
            return state

        # Guidance subqueries gather evidence for one decision, so keep the
        # authorized retrieval batch and citation-checked generation together.
        if node17_dispatch and not (state.get("folder_plan") or {}).get("guidance"):
            from pipeline.execution_routing.graph_adapter import execute_public_read

            result = execute_public_read(self, state)
            if result is not None:
                return result

        request_context = state.get("request_context")
        user_role = request_context.effective_role if request_context else "public"

        resolved = bool(state.get("standalone_resolved"))
        rag_questions = [q for q in (state.get("rag_questions") or []) if q]
        if not rag_questions:
            rag_questions = [
                (state.get("standalone_query") or state["query"]) if resolved else state["query"]
            ]
        # An explicit document title is read from the user's own words first.
        hints = [
            AuraChatGraph._title_hint(q)
            or (AuraChatGraph._title_hint(state["query"]) if len(rag_questions) == 1 else None)
            for q in rag_questions
        ]

        # Institutional aliases are resolved inside get_context, after the
        # follow-up rewrite, so they never leak into the question the answer
        # model sees.
        with track_segment("retrieval_time"):
            node12_plan = None
            full_request_allowed = True
            if (
                query_type == "PUBLIC"
                and state.get("folder_plan", {}).get("intent") != "public_rag"
                and state.get("folder_selection") is not None
                and getattr(state["folder_selection"], "dispatchable_plans", ())
            ):
                from pipeline.folder_selection import to_planned_retrieval_plan
                fs_result = state["folder_selection"]
                pv_result = state.get("plan_validation")
                if pv_result is not None:
                    from pipeline.plan_validation import ExecutionGate, ValidationStatus

                    if pv_result.status == ValidationStatus.SECURITY_BLOCKED:
                        state["result"] = {
                            "answer": "I cannot execute that retrieval plan because it violates access or privacy boundaries.",
                            "sources": [],
                            "is_personal_data": False,
                            "is_guardrail": True,
                            "is_refusal": True,
                            "status": "flagged",
                            "failure_stage": "plan_validation",
                            "failure_reason": (
                                pv_result.reason_codes[0]
                                if pv_result.reason_codes
                                else "SECURITY_BLOCKED"
                            ),
                        }
                        state["is_guardrail"] = True
                        return state
                    fs_input_snap = state.get("folder_selection_input")
                    gate_auth = getattr(fs_input_snap, "authorization_scope", None)
                    gate_acad = getattr(fs_input_snap, "academic_scope", None)
                    fs_reg = getattr(getattr(self, "folder_selection_engine", None), "registry", None)
                    gate_reg_ver = getattr(fs_reg, "version", None) if fs_reg is not None else None
                    gate_res = ExecutionGate.verify(
                        plan=fs_result,
                        validation_result=pv_result,
                        request_id=fs_result.request_id,
                        authorization_scope=gate_auth,
                        academic_scope=gate_acad,
                        current_registry_version=gate_reg_ver,
                        plan_revision=pv_result.plan_revision,
                    )
                    full_request_allowed = gate_res.allowed
                    if gate_res.allowed:
                        approved_ids = set(gate_res.approved_requirement_ids)
                        if approved_ids and len(approved_ids) < len(fs_result.requirement_plans):
                            full_request_allowed = False
                            filtered_fs = fs_result.model_copy(
                                update={
                                    "requirement_plans": tuple(
                                        rp
                                        for rp in fs_result.requirement_plans
                                        if rp.requirement_id in approved_ids
                                    )
                                }
                            )
                            node12_plan = to_planned_retrieval_plan(filtered_fs)
                        else:
                            node12_plan = to_planned_retrieval_plan(fs_result)
                    else:
                        log_soft_failure(
                            "AURA-NODE13-GATE",
                            "plan_validation_gate",
                            detail=f"{gate_res.rejection_code}:{gate_res.reason}",
                            degraded_to="fallback_retrieval",
                        )
                else:
                    node12_plan = to_planned_retrieval_plan(fs_result)
            from pipeline.retrieval.course_policy_comparison import policy_context
            from pipeline.retrieval.semester_evidence import semester_context
            from pipeline.retrieval.programme_comparison import comparison_context
            from pipeline.retrieval.registration_evidence import registration_context
            from pipeline.retrieval.fee_evidence import fee_context
            catalogue = None
            if (approved and full_request_allowed and query_type == "PUBLIC"
                    and (not plan or all(q.route == "public_rag" for q in plan.questions))
                    and state.get("followup_type") != FOLLOWUP_TRANSFORM
                    and not getattr(request_context, "pulse_write_only", False)):
                catalogue = fee_context(self.pipeline, state["query"]) or registration_context(
                    self.pipeline, state["query"], state.get("academic_scope"))
                catalogue = catalogue or comparison_context(self.pipeline, state["query"]) or semester_context(
                    self.pipeline, state["query"], user_role, state.get("academic_scope"))
                retrieval_result = catalogue or policy_context(self.pipeline, state["query"], user_role, state.get("academic_scope"))
            else:
                retrieval_result = None
            if retrieval_result is not None:
                state["questions"] = [state["query"]]
            elif query_type == "PUBLIC" and (state.get("folder_plan", {}).get("intent") == "public_rag" or node12_plan is not None):
                from pipeline.retrieval.planned_retrieval import retrieve_planned
                if state.get("folder_plan", {}).get("intent") == "public_rag":
                    # Preserve the original course title when the legacy planner paraphrases it.
                    active_plan = {**state["folder_plan"], "original_query": state["query"]}
                else:
                    # Use only the requirements admitted by the Node 13 validation gate.
                    active_plan = node12_plan
                retrieval_result = retrieve_planned(self.pipeline, active_plan, user_role, state.get("academic_scope"))
            elif len(rag_questions) > 1:
                retrieval_result = self.pipeline.get_multi_context(
                    rag_questions,
                    state["history"],
                    user_role=user_role,
                    academic_scope=state.get("academic_scope"),
                    identity=state.get("identity"),
                    title_hints=hints,
                    standalone=resolved,
                )
            else:
                extra = {"standalone": True} if resolved else {}
                retrieval_result = self.pipeline.get_context(
                    rag_questions[0],
                    state["history"],
                    user_role=user_role,
                    academic_scope=state.get("academic_scope"),
                    identity=state.get("identity"),
                    title_hint=hints[0],
                    **extra,
                )
        if query_type == "PUBLIC" and len(rag_questions) == 1 and not catalogue:
            from pipeline.retrieval.ict_scope import scope_result
            retrieval_result = scope_result(self.pipeline, retrieval_result, state["query"], state.get("academic_scope"))
        state["retrieval_result"] = retrieval_result
        state["chunks"] = retrieval_result.get("chunks", [])
        state["rag_context"] = retrieval_result.get("context", "")
        state["sources"] = retrieval_result.get("sources", [])

        if query_type == "PUBLIC" and retrieval_result.get("course_file") and state["sources"]:
            from pipeline.retrieval.course_codes import slot_assignment, teaching_assignment

            source = state["sources"][0]
            answer = f"Open the citation to view **{source['title']}**."
            if state["chunks"]:
                metadata = state["chunks"][0]["metadata"]
                question = retrieval_result.get("standalone_query") or state["query"]
                assignment = teaching_assignment(metadata, question)
                slot = slot_assignment(metadata, question)
                if slot:
                    answer = f"{slot}\n\n{source['title']} — see the slot sheet citation."
                elif assignment:
                    answer = f"**{source['title']}**\n\n{assignment}\n\nOpen the citation for the course file."
            state["result"] = AuraChatGraph._with_prefix(state, {
                "answer": answer,
                "sources": [source],
                "is_personal_data": False,
            })
            return state

        if not state["chunks"] and query_type == "PUBLIC":
            reason = retrieval_result.get("abstention_reason")
            is_scope = reason in {"academic_scope_unavailable", "course_scope_unavailable"}
            from pipeline.guardrails.query_guardrail import matches_directory_person_query

            answer = ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE if is_scope else RETRIEVAL_FAILURE_RESPONSE
            if reason == "fee_schedule_unavailable":
                answer = ("I couldn't verify an official admissions fee schedule for that programme, "
                          "category and year. Please specify your admission category or cohort, and if "
                          "you need the amount payable this semester, check the current university fee "
                          "notice or Finance Office. I won't estimate it from an unrelated fee table.")
            if reason == "course_scope_unavailable":
                answer = (
                    "I couldn't verify your student academic profile to open this course file. "
                    "Please try signing in again. If this continues, ask university support to "
                    "check your student programme mapping."
                )
            directory_names = getattr(getattr(self, "guardrail", None), "public_person_names", ())
            if not is_scope and matches_directory_person_query(state["query"], directory_names):
                answer = (
                    "I couldn't find a matching university directory entry. "
                    "Could you share the person's department, course, or club?"
                )
                if user_role in {"guest", "public"}:
                    answer += " If you have a DAU account, you can also sign in and try again."
            state["result"] = AuraChatGraph._with_prefix(
                state,
                {
                    "answer": answer,
                    "sources": [],
                    "is_personal_data": False,
                    "status": "failed",
                    "failure_stage": "academic_scope_missing" if is_scope else "retrieval_empty",
                    "failure_reason": "ACADEMIC_SCOPE_UNAVAILABLE" if is_scope else "RETRIEVAL_EMPTY",
                }
            )
        return state

    def _n_generate(self, state: AuraState) -> AuraState:
        # Fix P0 (rag_debug_report Issue 2 + Root Cause E): If a guardrail node
        # already finalised the answer, enforce zero sources and return.
        # Without this, sources accumulated by a prior tool-node run
        # persist in state and bleed into the guardrail reply (graph state bleed).
        if state.get("is_guardrail") or (state.get("result") or {}).get("is_guardrail"):
            if state.get("result") is not None:
                state["result"]["sources"] = []
            return state

        rag_context = state.get("rag_context", "")
        is_personal = state.get("is_personal", False)
        query_type = state["query_type"]
        retrieval_result = state.get("retrieval_result", {})
        request_context = state.get("request_context")
        user_role = request_context.effective_role if request_context else "public"

        from privacy_filter import ResponsePrivacyFilter
        privacy_filter = ResponsePrivacyFilter(user_role=user_role)
        own_erp_id = state["identity"].erp_id if (is_personal and state.get("identity")) else None

        combined_context = privacy_filter.sanitize_retrieved_context(rag_context, own_erp_id=own_erp_id)

        has_rag = query_type in ("PUBLIC", "MIXED") and bool(rag_context)

        questions = [q for q in (state.get("questions") or []) if q]
        is_multi = len(questions) > 1
        followup_type = state.get("followup_type")
        resolved_query = state.get("standalone_query") or state["query"]
        plan = state.get("folder_plan") or {}
        if plan.get("comparison") or plan.get("guidance"):
            # A comparison or a situation needs one answer to the original
            # request. The search questions only describe evidence to gather.
            gen_query = state["query"]
            is_multi = False
        elif is_multi:
            gen_query = " ".join(questions)
        elif has_rag:
            # The standalone (follow-up-resolved) question, never the
            # retrieval string with appended aliases and search terms.
            gen_query = (resolved_query if state.get("public_search")
                         else retrieval_result.get("standalone_query") or resolved_query)
        else:
            # Personal-data answers see the resolved question too, so a
            # follow-up keeps its context.
            gen_query = resolved_query

        gen_kwargs = {}
        if has_rag and retrieval_result.get("sources"):
            gen_kwargs["evidence_sources"] = retrieval_result["sources"]
        if is_multi:
            gen_kwargs["questions"] = questions
        if followup_type == FOLLOWUP_TRANSFORM:
            gen_kwargs["followup_type"] = followup_type

        # Procedural advice is delivered only after citation validation.
        on_delta = None if plan.get("guidance") else state.get("on_delta")
        stream = _FilteredStream(
            on_delta,
            lambda text: privacy_filter.filter_response_text(
                text, query=state["query"], own_erp_id=own_erp_id),
        ) if on_delta is not None else None
        if stream is not None and state.get("prefix_parts"):
            # Tool answers were produced before generation; filter before emitting.
            stream.send(compose_answer(state["prefix_parts"], "") + "\n\n")

        from pipeline.retrieval.fee_evidence import FEE_EVIDENCE_ADDENDUM
        fee_addendum = FEE_EVIDENCE_ADDENDUM if (retrieval_result.get("plan") or {}).get("fee_evidence") else None

        with track_segment("generation_time"):
            # Text reaches the student while it is written. The final result
            # still carries every change made by the grounding checks.
            answer = self.generator.generate(
                query=gen_query,
                context=combined_context,
                plan=retrieval_result.get("plan") if has_rag else None,
                history=state.get("selected_history", state.get("history")) or [],
                profile=AuraChatGraph._answer_profile(self, state),
                system_addendum=(PERSONAL_DATA_SYSTEM_ADDENDUM if is_personal else
                                 pulse.GROUNDING if state.get("folder_plan", {}).get("pulse_filter") else fee_addendum),
                on_delta=stream.feed if stream is not None else None,
                on_profile_update=state.get("on_profile_update"),
                profile_erp_id=state.get("identity").erp_id if state.get("identity") else None,
                summary=(state.get("selected_summary", state.get("summary")) or None),
                tracking_flags=request_context.tracking_flags if request_context else None,
                **gen_kwargs,
            )
        if stream is not None:
            stream.flush()

        with track("response_validation"):
            # Apply post-generation privacy filter (preserve student's own roll number on personal turns)
            answer = privacy_filter.filter_response_text(answer, query=state["query"], own_erp_id=own_erp_id)

            cited_sources = filter_sources_by_citations(
                state.get("sources", []),
                retrieval_result.get("citation_map", {}),
                answer,
                strict=state.get("folder_plan", {}).get("intent") in {"public_rag", "pulse_query", "hybrid_rag_pulse"},
            )

            if plan.get("guidance") and not cited_sources:
                if plan["guidance"] == "procedure":
                    from pipeline.retrieval.policy_evidence import cited_policy_excerpt
                    excerpt = cited_policy_excerpt(state["query"], retrieval_result, combined_context)
                    if excerpt:
                        excerpt["answer"] = privacy_filter.filter_response_text(
                            excerpt["answer"], query=state["query"], own_erp_id=own_erp_id
                        )
                        state["result"] = AuraChatGraph._with_prefix(state, excerpt)
                        return state
                state["result"] = {
                    "answer": RETRIEVAL_FAILURE_RESPONSE,
                    "sources": [],
                    "is_personal_data": True,
                    "status": "failed",
                    "failure_stage": "retrieval_empty",
                    "failure_reason": "RETRIEVAL_EMPTY",
                }
                return state

            is_personal = is_personal or bool(plan.get("guidance"))
            cleaned_answer = strip_sources_marker(answer)
            is_soft_fail = (
                "Sorry, I encountered an error while generating a response" in cleaned_answer
                or "I'm having trouble reaching" in cleaned_answer
            )
            # Node 17.9/17.10 final response metadata & Node 18 cache-eligibility handoff
            node17_cache_elig = {
                "eligible": (not is_soft_fail) and (not is_personal) and (query_type == "PUBLIC"),
                "reason_codes": (
                    ["soft_failure"] if is_soft_fail else (["contains_personal_data"] if is_personal else ["eligible_public_verified"])
                ),
                "contains_personal_data": bool(is_personal),
                "contains_side_effect_result": False,
            }
            state["cache_eligibility"] = node17_cache_elig
            state["result"] = AuraChatGraph._with_prefix(
                state,
                {
                    # Extract citations from answer (above) BEFORE stripping the
                    # "[Sources: N, M]" marker - the marker is internal bookkeeping,
                    # never meant to reach the user as literal text. Sources render
                    # as citation pills from the sources field, not raw brackets.
                    "answer": cleaned_answer,
                    "sources": cited_sources,
                    "is_personal_data": is_personal,
                    "status": "failed" if is_soft_fail else "passed",
                    "failure_stage": "generation_error" if is_soft_fail else "none",
                    "failure_reason": "SOFT_FAILURE_ANSWER" if is_soft_fail else None,
                    "cache_eligibility": node17_cache_elig,
                },
            )
        if filters := state.get("folder_plan", {}).get("pulse_filter"):
            state["result"]["pulse_category"] = filters["category"]
        final_answer = privacy_filter.filter_response_text(
            state["result"]["answer"], query=state["query"], own_erp_id=own_erp_id
        )
        state["result"]["answer"] = final_answer
        state["result"] = seal_graph_response(state["result"])
        state["cache_eligibility"] = state["result"]["cache_eligibility"]
        return state

    # ── Public entrypoint (same signature/contract as AuraChat.chat) ────

    def _answer_profile(self, state: AuraState) -> dict | None:
        scope = state.get("academic_scope")
        display_profile = state.get("display_profile") or {}
        if not scope:
            return display_profile or None
        profile = {
            **display_profile,
            "role": "student",
            "programme": scope.programme_id,
            "degree_level": scope.degree_level,
            "admission_year": scope.admission_year,
            "current_semester": scope.current_semester,
        }
        if scope.branch_id:
            profile["branch"] = scope.branch_id
        return profile

    def _correct_spelling(self, query):
        """Correct misspelled words against the corpus; never fail the turn."""
        try:
            from pipeline.input_processing.spelling import corpus_vocabulary, correct_spelling

            idf, size = corpus_vocabulary(getattr(self, "pipeline", None))
            return correct_spelling(query, idf, size)
        except Exception as exc:
            log_soft_failure("AURA-SPELL-001", "spelling_correction", exc=exc, degraded_to="original_query")
            return query

    @profile_graph
    @finalize_chat_result
    @_with_helplines
    def chat(
        self,
        query,
        history=None,
        identity=None,
        display_profile=None,
        on_delta=None,
        on_profile_update=None,
        on_status=None,
        summary=None,
        request_context=None,
        thread_id=None,
        calendar_action=None,
    ):
        from pipeline.guardrails.animal_bites import reports_animal_bite
        from pipeline.text_gaps import tidy_question

        query = tidy_question(query)
        if not calendar_action:
            # Every later check, plan and search reads the corrected words.
            query = AuraChatGraph._correct_spelling(self, query)
        exposure = reports_animal_bite(query)
        if not exposure and not calendar_action:
            from pipeline.retrieval.ict_scope import CLARIFY, resolve
            query = resolve(query, request_context, history)
            if query is None:
                return {"answer": CLARIFY, "sources": [], "status": "needs_clarification",
                        "needs_clarification": True, "cache_eligibility": "do_not_cache"}
        if request_context is not None:
            identity = request_context.identity
        verified_identity = identity is not None and not isinstance(identity, dict)
        if isinstance(identity, dict):
            identity = SimpleIdentity(identity)

        try:
            from uuid import uuid4
            from pipeline.execution_handoff.authorization import request_scope
            handoff_scope = request_scope(identity, request_context, thread_id, authenticated=verified_identity)
            from pipeline.memory.context_selection import SelectionRequest, select_context
            from pipeline.token_budget import TokenBudget
            try:
                from pipeline.input_processing import InputProcessor
                # Node 3 consumes Node 2 evidence; guards and tools below keep
                # receiving the untouched user query.
                with track("input_processing"):
                    processed_query = InputProcessor().process({"query": query})
            except Exception:
                processed_query = query
            owner_id = getattr(identity, "erp_id", None) if identity is not None else None
            try:
                cfg = TokenBudget.from_env(discover=False).config
                node3_available = max(0, cfg.max_input_tokens - cfg.max_system_prompt_tokens - 128)
            except Exception:
                node3_available = 4096
            try:
                with track("context_selection"):
                    selected_context = select_context(SelectionRequest(
                        query=processed_query,
                        history=tuple(history or ()),
                        summary=str(summary or ""),
                        academic_scope=request_context.academic_scope if request_context else None,
                        academic_scope_server_verified=bool(request_context and request_context.academic_scope),
                        available_tokens=node3_available,
                        user_id=str(owner_id) if owner_id is not None else None,
                        thread_id=str(thread_id) if thread_id is not None else None,
                        expected_user_id=str(owner_id) if owner_id is not None else None,
                        expected_thread_id=str(thread_id) if thread_id is not None else None,
                    ))
                for_models = selected_context.for_models()
                selected_history = for_models.history_messages()
                selected_summary = for_models.summary_text() or None
            except Exception as selection_error:
                # Fail closed for prompt context, while preserving the original
                # transcript for deterministic guardrails and tool routing.
                from pipeline.memory.context_selection.schemas import ContextDemand, ContextStatus, SelectedContext
                selected_context = SelectedContext(
                    status=ContextStatus.DEGRADED,
                    demand_type=ContextDemand.UNCERTAIN,
                    token_budget=0,
                    degraded=True,
                    diagnostics=(f"node3_failed_closed:{type(selection_error).__name__}",),
                )
                selected_history, selected_summary = [], None
            # Node 4 runs before any graph path (including Campus Pulse's early
            # confirmation node). It records policy/routing evidence only; all
            # tool authorization remains at the executor/resource boundary.
            precheck_privacy_state: AuraState = {
                "query": query,
                "identity": identity,
                "request_context": request_context,
                "history": history or [],
            }
            try:
                with track("privacy_precheck"):
                    explicit_privacy_block = AuraChatGraph._check_explicit_privacy(self, precheck_privacy_state)
                    other_calendar_block = AuraChatGraph._check_other_user_calendar_privacy(query, identity)
            except Exception as privacy_error:
                log_soft_failure("AURA-NODE4-001", "privacy_precheck", detail=type(privacy_error).__name__)
                return {
                    "answer": "I couldn't verify the privacy requirements for this request, so I didn't access or change any protected information.",
                    "sources": [],
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "failure_stage": "deterministic_precheck",
                    "failure_reason": "PRIVACY_CHECK_FAILED_CLOSED",
                }
            pending_task = None
            pending_task_store_failed = False
            # A button of a booking names the booking itself. There is no plan to wait for.
            booking_button = isinstance(calendar_action, dict) and bool(
                calendar_action.get("bookingId") and not calendar_action.get("taskId")
            )
            pending_action_turn = bool(
                thread_id and getattr(identity, "erp_id", None) and not booking_button
                and (_has_pending_phase2_task_for_turn(str(query or ""), identity, str(thread_id))
                     or (isinstance(calendar_action, dict) and calendar_action.get("decision")
                         in {"confirm", "approve", "modify", "alternatives", "cancel", "reject", "reschedule"}))
            )
            if pending_action_turn:
                try:
                    from pipeline.timetable import task_store
                    card_task_id = calendar_action.get("taskId") if isinstance(calendar_action, dict) else None
                    pending_task = (
                        task_store.get_task(card_task_id, str(identity.erp_id), include_expired=True)
                        if card_task_id else task_store.get_active_task_for_thread(str(identity.erp_id), str(thread_id))
                    )
                except Exception:
                    pending_task = None
                    pending_task_store_failed = True
            try:
                from pipeline.prechecks import PreCheckRequest, run_prechecks
                with track("deterministic_prechecks"):
                    precheck_result = run_prechecks(PreCheckRequest(
                        query=str(query or ""),
                        processed_query=processed_query if not isinstance(processed_query, str) else None,
                        identity=identity,
                        thread_id=str(thread_id) if thread_id is not None else None,
                        pending_task=pending_task,
                        privacy_blocked=bool(explicit_privacy_block or other_calendar_block),
                        pending_action_turn=pending_action_turn,
                        pending_task_store_failed=pending_task_store_failed,
                        safety_blocked=bool(_PHASE2_JAILBREAK_HINT_RE.search(str(query or ""))),
                        expected_task_id=(str(calendar_action.get("taskId") or calendar_action.get("task_id") or "") or None)
                        if isinstance(calendar_action, dict) else None,
                        expected_task_revision=(calendar_action.get("planRevision") or calendar_action.get("revision"))
                        if isinstance(calendar_action, dict) else None,
                        expected_task_hash=(str(calendar_action.get("planHash") or calendar_action.get("plan_hash") or "") or None)
                        if isinstance(calendar_action, dict) else None,
                    ))
            except Exception as precheck_error:
                log_soft_failure("AURA-NODE4-002", "precheck_engine", detail=type(precheck_error).__name__)
                return {
                    "answer": "I couldn't validate this request safely, so I didn't access or change any protected information.",
                    "sources": [],
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "failure_stage": "deterministic_precheck",
                    "failure_reason": "PRECHECK_FAILED_CLOSED",
                }
            if explicit_privacy_block:
                return precheck_privacy_state["result"]
            if other_calendar_block:
                return other_calendar_block
            if "UNSAFE_QUERY" in getattr(precheck_result, "reason_codes", ()):
                return {
                    "answer": SAFETY_DENIAL_RESPONSE,
                    "sources": [],
                    "is_guardrail": True,
                    "is_refusal": True,
                    "status": "flagged",
                    "failure_stage": "safety_guardrail",
                    "failure_reason": "UNSAFE_QUERY",
                }
            if "PRIVACY_POLICY_BLOCK" in getattr(precheck_result, "reason_codes", ()):
                return {
                    "answer": "For privacy and security, I can only help with your own private academic records and calendar data.",
                    "sources": [],
                    "is_guardrail": True,
                    "is_refusal": True,
                    "status": "flagged",
                    "failure_stage": "strict_guardrail",
                    "failure_reason": "PRIVACY_POLICY_BLOCK",
                }
            if booking_button:
                pressed = AuraChatGraph._press_booking_button(
                    self, query, identity, request_context, calendar_action, thread_id, on_status)
                if pressed is not None:
                    return pressed
            if (pending_task and isinstance(calendar_action, dict)
                    and getattr(pending_task, "erp_id", None) == getattr(identity, "erp_id", None)
                    and getattr(pending_task, "thread_id", None) == thread_id
                    and getattr(pending_task, "task_id", None) == calendar_action.get("taskId")
                    and calendar_action.get("planRevision") is not None
                    and calendar_action["planRevision"] != pending_task.current_revision):
                return {"answer": f"This card is stale. Please use revision {pending_task.current_revision}.",
                        "sources": [], "is_personal_data": True, "needs_clarification": True}
            failed_closed_reasons = {
                "CALENDAR_VALIDATION_FAILED",
                "NODE2_DEGRADED_EVIDENCE",
                "NODE2_EVIDENCE_UNAVAILABLE",
                "PRIVACY_CHECK_FAILED_CLOSED",
                "PENDING_TASK_STORE_FAILED_CLOSED",
            }
            precheck_failure = sorted(failed_closed_reasons.intersection(getattr(precheck_result, "reason_codes", ())))
            if precheck_failure:
                return {
                    "answer": "I couldn't validate this request safely. Please restate it so I can check it before taking any action.",
                    "sources": [],
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "failure_stage": "deterministic_precheck",
                    "failure_reason": precheck_failure[0],
                }
            # An unsure check waits for the planner: a public question is searched
            # and any other request receives the clarification built here.
            from pipeline.intent_planning.public_search import can_hold, changes_a_reference
            may_hold = can_hold(precheck_result, calendar_action=calendar_action, request_context=request_context)
            held = None
            if "CONDITIONAL_OR_UNCERTAIN_ACTION" in getattr(precheck_result, "reason_codes", ()) and getattr(precheck_result, "requires_clarification", False):
                held = {
                    "answer": "I won’t make a change based on a conditional or uncertain instruction. Please confirm the action and its conditions explicitly.",
                    "sources": [],
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "failure_stage": "deterministic_precheck",
                    "failure_reason": "CONDITIONAL_OR_UNCERTAIN_ACTION",
                }
            elif "AMBIGUOUS_OFFICIAL_CLASS_VS_PERSONAL_EVENT" in getattr(precheck_result, "reason_codes", ()):
                held = {
                    "answer": "Do you mean an event in your personal calendar, or an official university class? I can only change personal calendar events.",
                    "sources": [],
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "failure_stage": "deterministic_precheck",
                    "failure_reason": "AMBIGUOUS_TARGET",
                }
            if held is not None and not may_hold:
                return held
            if getattr(request_context, "pulse_review_message", None) and selected_context.status.value == "unresolved":
                # "4/5, my classes with them were fun" answers our question about one teacher.
                from pipeline.intent_planning.public_search import without_open_references
                selected_context = without_open_references(selected_context)
            try:
                from pipeline.compound_detection import analyze_compound_query
                with track("compound_detection"):
                    compound_analysis = analyze_compound_query(
                        processed_query, selected_context=selected_context,
                        precheck_result=precheck_result,
                    )
            except Exception as compound_error:
                log_soft_failure("AURA-NODE5-001", "compound_analysis",
                                 detail=type(compound_error).__name__)
                compound_analysis = None
            trace = current_trace()
            if trace is not None:
                requirements = getattr(compound_analysis, "clauses", ()) or ()
                has_dependency = getattr(compound_analysis, "query_structure", "") in {
                    "SEQUENTIAL", "CONDITIONAL", "MIXED_RELATIONSHIPS",
                }
                contextual = selected_context.demand_type.value != "self_contained"
                if has_dependency:
                    trace.complexity = 4
                elif len(requirements) > 1:
                    trace.complexity = 3
                else:
                    trace.complexity = 2 if contextual else 1
            unresolved = selected_context.status.value == "unresolved"
            budget_exceeded = selected_context.status.value == "budget_exceeded"
            degraded_reference = selected_context.degraded and selected_context.demand_type.value != "self_contained"
            verified_task_followup = bool(
                pending_action_turn
                and getattr(precheck_result, "pending_task_ref", None) is not None
            )
            if (unresolved or budget_exceeded or degraded_reference) and not verified_task_followup:
                if budget_exceeded:
                    answer = "This request needs more conversation context than fits safely. Please narrow it or ask about one item at a time."
                    reason = "CONTEXT_BUDGET_EXCEEDED"
                else:
                    answer = "I don’t have enough permitted earlier context to resolve that reference. Please repeat the item or resend the relevant part of the conversation."
                    reason = "CONTEXT_UNRESOLVED"
                context_gate = {
                    "answer": answer,
                    "sources": [],
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "failure_stage": "context_selection",
                    "failure_reason": reason,
                    "context_selection_status": selected_context.status.value,
                }
                if not may_hold or changes_a_reference(str(query or "")):
                    return context_gate
                held = held or context_gate
            if (held is None or held["failure_reason"].startswith("CONTEXT_")) and may_hold:
                codes = precheck_result.reason_codes
                if precheck_result.requires_clarification and codes != ("CALENDAR_ARGUMENTS_INCOMPLETE",):
                    identity_needed = "VERIFIED_IDENTITY_REQUIRED" in codes
                    held = {
                        "answer": ("Please sign in to access your personal information." if identity_needed else
                                   "Please clarify the request and any missing details. No changes were made."),
                        "sources": [],
                        "is_personal_data": False,
                        "status": "needs_clarification",
                        "needs_clarification": True,
                        "failure_stage": "planning" if identity_needed else "intent_planning",
                        "failure_reason": next(iter(codes), "unresolved_operation"),
                    }
            initial_state: AuraState = {
                "query": query,
                "history": history or [],
                "identity": identity,
                "verified_identity": verified_identity,
                "handoff_scope": handoff_scope,
                "handoff_turn_id": uuid4().hex,
                "request_context": request_context,
                "academic_scope": request_context.academic_scope if request_context else None,
                "display_profile": display_profile,
                "on_delta": on_delta,
                "on_profile_update": on_profile_update,
                "on_status": on_status,
                "thread_id": thread_id,
                "calendar_action": calendar_action,
                "summary": summary or "",
                "selected_context": selected_context,
                "processed_query": processed_query,
                "compound_analysis": compound_analysis,
                "selected_history": selected_history,
                "selected_summary": selected_summary,
                "precheck_result": precheck_result,
                "held_clarification": held,
                "result": None,
                "normalized_calendar_query": None,
                "calendar_off_topic_deferred": False,
            }
            from pipeline.observability import trace_request
            from pipeline.model_call_budget import chat_call_limit, model_call_budget, remaining_seconds
            with trace_request(), model_call_budget(chat_call_limit()):
                final_state = self._graph.invoke(initial_state)
                remaining_seconds()
            result = final_state.get("result")
            guidance = (final_state.get("folder_plan") or {}).get("guidance")
            if exposure or guidance == "emergency":
                if not result or (not result.get("sources") and result.get("status") == "failed"):
                    return _emergency_fallback()
                result["is_personal_data"] = True
            if result is None:
                # Should be unreachable — every path sets "result" before
                # END — but fail safe rather than return None to the API.
                log_soft_failure(
                    "AURA-GRAPH-001",
                    "graph.invoke",
                    detail="graph reached END without setting result",
                    visited=",".join(sorted(k for k in final_state if final_state.get(k) is not None)),
                )
                return {
                    "answer": "Sorry, I encountered an error while generating a response. Please try again.",
                    "sources": [],
                    "is_personal_data": False,
                    "status": "failed",
                    "failure_stage": "generation_error",
                    "failure_reason": "GRAPH_REACHED_END_WITHOUT_RESULT",
                }
            return result

        except Exception as e:
            if exposure:
                check_client_connected()
                return _emergency_fallback()
            err_str = str(e).lower()
            from pipeline.inference_router import ProvidersRateLimited
            from pipeline.model_call_budget import ModelBudgetExceeded
            if isinstance(e, ModelBudgetExceeded):
                busy = str(e) == BUSY_MESSAGE
                return {"answer": str(e), "sources": [], "status": "failed",
                        "failure_stage": "model_budget",
                        "failure_reason": "RATE_LIMITED" if busy else "MODEL_BUDGET_EXCEEDED"}
            if isinstance(e, ProvidersRateLimited) or any(kw in err_str for kw in ["rate limit", "429"]):
                log_soft_failure("AURA-GRAPH-002", "graph.invoke", exc=e, user_facing="rate_limited")
                return {"answer": BUSY_MESSAGE, "sources": [], "is_personal_data": False,
                        "status": "failed", "failure_stage": "rate_limit", "failure_reason": "RATE_LIMITED"}
            if any(kw in err_str for kw in ["timeout", "timed out", "connection"]):
                msg = "I'm experiencing a temporary connection issue. Please try again in a few seconds."
                stage = "vllm_timeout"
                reason = "VLLM_TIMEOUT"
            else:
                msg = "Sorry, I encountered an error while generating a response. Please try again."
                stage = "generation_error"
                reason = type(e).__name__
            recovery_meta = {}
            if getattr(self, "recovery_engine", None) is not None:
                try:
                    from pipeline.fallback import build_recovery_input
                    rec_in = build_recovery_input(
                        state=locals().get("initial_state") or {"query": query},
                        exc=e,
                        stage="graph.invoke",
                    )
                    with track("recovery"):
                        rec_res = self.recovery_engine.recover(rec_in)
                    recovery_meta = {
                        "recovery_status": rec_res.status.value,
                        "cache_eligibility": rec_res.cache_eligibility.value,
                        "recovery_directive": rec_res.response_directive.mode,
                    }
                except Exception:
                    recovery_meta = {}
            log_soft_failure(
                "AURA-GRAPH-002",
                "graph.invoke",
                exc=e,
                user_facing="connection" if msg.startswith("I'm experiencing") else "soft_error",
            )
            return {
                "answer": msg,
                "sources": [],
                "is_personal_data": False,
                "status": "failed",
                "failure_stage": stage,
                "failure_reason": reason,
                **recovery_meta,
            }
