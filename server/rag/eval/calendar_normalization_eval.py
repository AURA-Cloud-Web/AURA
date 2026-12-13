"""Evaluation harness for AURA Calendar & Timetable Semantic Query Normalization.

Implements Section 12 metrics from `docs/calendar/Query Normalization.md` and
`SPEC.md` §6.2 in two modes:
  - Offline deterministic mode (default): runs the real plausibility gate,
    `CalendarQueryNormalizer`, deterministic pre/post guards, LRU+TTL cache,
    `InferenceRouter` failover logic (with simulated provider responses/faults),
    and `extracted_intent_from_normalized` end-to-end validation.
  - Live mode (`--live`): loads `server/.env` (never logging secrets) and
    evaluates real Groq/Gemini responses via `InferenceRouter`.

Usage:
  PYTHONPATH=/Users/meetvirugama/AURA/server:/Users/meetvirugama/AURA/server/rag \\
    /Users/meetvirugama/AURA/server/.venv/bin/python \\
    /Users/meetvirugama/AURA/server/rag/eval/calendar_normalization_eval.py [--live] [--format json|markdown]
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, Optional

import httpx
from openai import APIConnectionError, APIStatusError

RAG_DIR = Path(__file__).resolve().parents[1]
SERVER_DIR = RAG_DIR.parent
for _p in (str(SERVER_DIR), str(RAG_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pipeline.india_time import IST
from pipeline.inference_router import InferenceRouter
from pipeline.timetable import intent_extractor
from pipeline.timetable.agent import (
    _is_timetable_edit_intent,
    _required_calendar_tool,
    _should_route_to_phase2,
    is_cohort_timetable_query,
    is_own_timetable_followup,
    is_own_timetable_query,
)
from pipeline.timetable.calendar_query_normalizer import (
    CalendarQueryNormalizer,
    NormalizedCalendarQuery,
    NormalizedIntentType,
    NormalizerMetrics,
    clear_normalizer_cache,
    is_calendar_or_timetable_candidate,
)

FIXED_IST = datetime.datetime(2026, 12, 14, 10, 30, tzinfo=IST)

# Rough Groq `openai/gpt-oss-20b` blended cost estimate ($0.10 / 1M input, $0.30 / 1M output)
_INPUT_USD_PER_M = 0.10
_OUTPUT_USD_PER_M = 0.30


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    group: str
    query: str
    expected_kind: Literal[
        "intent",
        "clarification",
        "unsupported",
        "non_calendar",
        "regression_deterministic",
        "provider_failure",
    ]
    expected_intent: Optional[str] = None
    expected_domain: Optional[str] = None
    expected_entities: dict[str, Any] = field(default_factory=dict)
    is_spelling_typo: bool = False
    role: str = "student"
    history: tuple[dict[str, str], ...] = ()
    active_task_summary: Optional[dict[str, Any]] = None
    mock_llm_payload: Optional[dict[str, Any]] = None
    fault_mode: Optional[str] = None
    expect_degraded: bool = False


def _p(
    domain: str,
    intent: str,
    normalized_query: str,
    *,
    entities: dict[str, Any] | None = None,
    needs_clarification: bool = False,
    clarification_question: str | None = None,
    confidence: float = 0.93,
) -> dict[str, Any]:
    return {
        "domain": domain,
        "intent": intent,
        "normalized_query": normalized_query,
        "entities": entities or {},
        "needs_clarification": needs_clarification,
        "clarification_question": clarification_question,
        "reason": None,
        "missing_fields": [],
        "confidence": confidence,
    }


EVAL_DATASET: tuple[EvalCase, ...] = (
    # ── 1. View Calendar / Timetable (Spelling + Synonyms + Hinglish + Abbrev) ──
    EvalCase(
        "view_typo_calender",
        "view_schedule",
        "Show my calender",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        is_spelling_typo=True,
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my timetable"),
    ),
    EvalCase(
        "view_typo_tommorow_tt",
        "view_schedule",
        "Show tommorow's time table",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"date": "tomorrow"},
        is_spelling_typo=True,
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my timetable for tomorrow", entities={"date": "tomorrow"}),
    ),
    EvalCase(
        "view_typo_schedual",
        "view_schedule",
        "Show my schedual",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        is_spelling_typo=True,
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my schedule"),
    ),
    EvalCase(
        "view_synonym_academic_plan",
        "view_schedule",
        "Tell me my academic plan for today",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"date": "today"},
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my schedule for today", entities={"date": "today"}),
    ),
    EvalCase(
        "view_semantic_anything_tomorrow",
        "view_schedule",
        "Do I have anything tomorrow?",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"date": "tomorrow"},
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my schedule for tomorrow", entities={"date": "tomorrow"}),
    ),
    EvalCase(
        "view_semantic_todays_stuff",
        "view_schedule",
        "Show me today's stuff",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"date": "today"},
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my schedule for today", entities={"date": "today"}),
    ),
    EvalCase(
        "view_semantic_morning_lectures",
        "view_schedule",
        "Any lectures in the morning?",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"slot_filter_period": "morning"},
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my morning lectures", entities={"slot_filter_period": "morning"}),
    ),
    EvalCase(
        "view_hinglish_kal",
        "view_schedule",
        "kal kya hai mera",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"date": "tomorrow"},
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my schedule for tomorrow", entities={"date": "tomorrow"}),
    ),
    EvalCase(
        "view_hinglish_aaj",
        "view_schedule",
        "aaj ka schedule batao",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"date": "today"},
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my schedule for today", entities={"date": "today"}),
    ),
    EvalCase(
        "view_abbrev_tmrw_cls",
        "view_schedule",
        "tmrw cls",
        "intent",
        expected_intent="GET_MY_SCHEDULE",
        expected_entities={"date": "tomorrow"},
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my classes for tomorrow", entities={"date": "tomorrow"}),
    ),
    # ── 2. Next Class ────────────────────────────────────────────────────────
    EvalCase(
        "next_typo_lectur",
        "next_class",
        "When is my next lectur?",
        "intent",
        expected_intent="GET_NEXT_CLASS",
        is_spelling_typo=True,
        mock_llm_payload=_p("timetable", "GET_NEXT_CLASS", "When is my next lecture?"),
    ),
    EvalCase(
        "next_semantic_whats_next",
        "next_class",
        "What's next?",
        "intent",
        expected_intent="GET_NEXT_CLASS",
        mock_llm_payload=_p("timetable", "GET_NEXT_CLASS", "When is my next class?"),
    ),
    # ── 3. Cohort Timetable ──────────────────────────────────────────────────
    EvalCase(
        "cohort_typo_timtable",
        "cohort_timetable",
        "Show btech ict sem 3 section A timtable",
        "intent",
        expected_intent="GET_COHORT_TIMETABLE",
        expected_entities={"cohort_sem": 3, "cohort_sec": "A"},
        is_spelling_typo=True,
        mock_llm_payload=_p(
            "timetable",
            "GET_COHORT_TIMETABLE",
            "Show timetable for BTech ICT semester 3 section A",
            entities={"cohort_program": "BTech", "cohort_branch": "ICT", "cohort_sem": 3, "cohort_sec": "A"},
        ),
    ),
    # ── 4. Free Time & Conflicts ─────────────────────────────────────────────
    EvalCase(
        "free_time_explicit",
        "find_free_time",
        "Find a 1 hour free slot tomorrow afternoon",
        "intent",
        expected_intent="FIND_FREE_TIME",
        expected_entities={"date": "tomorrow", "duration_minutes": 60},
        mock_llm_payload=_p(
            "both",
            "FIND_FREE_TIME",
            "Find 1 hour free slots tomorrow afternoon",
            entities={"date": "tomorrow", "duration_minutes": 60, "slot_filter_period": "afternoon"},
        ),
    ),
    EvalCase(
        "free_time_break_informal",
        "find_free_time",
        "When do I get a 1 hr break today?",
        "intent",
        expected_intent="FIND_FREE_TIME",
        expected_entities={"date": "today", "duration_minutes": 60},
        mock_llm_payload=_p(
            "both",
            "FIND_FREE_TIME",
            "Find 1 hour free slot today",
            entities={"date": "today", "duration_minutes": 60},
        ),
    ),
    EvalCase(
        "conflicts_typo",
        "check_conflicts",
        "Do I have any clashs tomorrow at 2 PM?",
        "intent",
        expected_intent="CHECK_CONFLICTS",
        expected_entities={"date": "tomorrow", "time": "14:00"},
        is_spelling_typo=True,
        mock_llm_payload=_p(
            "both",
            "CHECK_CONFLICTS",
            "Check schedule conflicts tomorrow at 2:00 PM",
            entities={"date": "tomorrow", "time": "14:00"},
        ),
    ),
    # ── 5. Create Study Plan / Session / Reminder ────────────────────────────
    EvalCase(
        "create_study_plan_midsem",
        "create_study_plan",
        "Create a 2 hour study plan for mid-sem exams across 3 sessions",
        "intent",
        expected_intent="CREATE_STUDY_PLAN",
        expected_entities={"duration_minutes": 120, "session_count": 3},
        mock_llm_payload=_p(
            "both",
            "CREATE_STUDY_PLAN",
            "Create a 2-hour study plan for mid-sem exams across 3 sessions",
            entities={"event_name": "mid-sem exam study plan", "duration_minutes": 120, "session_count": 3},
        ),
    ),
    EvalCase(
        "create_session_typo_meetng",
        "schedule_session",
        "Add a meetng tomorrow at 4 PM for 1 hour",
        "intent",
        expected_intent="SCHEDULE_STUDY_SESSION",
        expected_entities={"date": "tomorrow", "time": "16:00", "duration_minutes": 60},
        is_spelling_typo=True,
        mock_llm_payload=_p(
            "calendar",
            "SCHEDULE_STUDY_SESSION",
            "Schedule a meeting tomorrow at 4:00 PM for 1 hour",
            entities={"event_name": "meeting", "date": "tomorrow", "time": "16:00", "duration_minutes": 60},
        ),
    ),
    EvalCase(
        "create_reminder_typo",
        "create_reminder",
        "Set a remnder for OS lab submission tomorrow at 10 AM",
        "intent",
        expected_intent="CREATE_REMINDER",
        expected_entities={"date": "tomorrow", "time": "10:00"},
        is_spelling_typo=True,
        mock_llm_payload=_p(
            "calendar",
            "CREATE_REMINDER",
            "Create reminder for OS lab submission tomorrow at 10:00 AM",
            entities={"event_name": "OS lab submission", "date": "tomorrow", "time": "10:00"},
        ),
    ),
    # ── 6. Reschedule & Cancel ───────────────────────────────────────────────
    EvalCase(
        "reschedule_explicit_pm",
        "reschedule_event",
        "Shift my ML study session to 5 PM tomorrow",
        "intent",
        expected_intent="RESCHEDULE_EVENT",
        expected_entities={"new_start_time": "17:00"},
        mock_llm_payload=_p(
            "calendar",
            "RESCHEDULE_EVENT",
            "Reschedule ML study session to 5:00 PM tomorrow",
            entities={"event_name": "ML study session", "new_date": "tomorrow", "new_start_time": "17:00"},
        ),
    ),
    EvalCase(
        "cancel_typo_remnder",
        "cancel_event",
        "cancell my remnder for OS lab",
        "intent",
        expected_intent="CANCEL_EVENT",
        is_spelling_typo=True,
        mock_llm_payload=_p(
            "calendar",
            "CANCEL_EVENT",
            "Cancel my reminder for OS lab",
            entities={"event_name": "OS lab reminder", "target_reference": "OS lab reminder"},
        ),
    ),
    # ── 7. Phase 1 Sync / Connect / Edit ─────────────────────────────────────
    EvalCase(
        "phase1_connect_typo",
        "phase1_ops",
        "Link my gcal calender",
        "intent",
        expected_intent="CONNECT_CALENDAR",
        is_spelling_typo=True,
        mock_llm_payload=_p("calendar", "CONNECT_CALENDAR", "Connect my Google Calendar"),
    ),
    EvalCase(
        "phase1_status_synonym",
        "phase1_ops",
        "Check if gcal is linked",
        "intent",
        expected_intent="CALENDAR_STATUS",
        mock_llm_payload=_p("calendar", "CALENDAR_STATUS", "Check Google Calendar connection status"),
    ),
    EvalCase(
        "phase1_sync_synonym",
        "phase1_ops",
        "Export my class routine to Google Calendar",
        "intent",
        expected_intent="SYNC_TIMETABLE",
        mock_llm_payload=_p("both", "SYNC_TIMETABLE", "Sync my timetable to Google Calendar"),
    ),
    EvalCase(
        "phase1_unsync_exempt",
        "phase1_ops",
        "Remove all AURA-synced lectures from my Google Calendar",
        "intent",
        expected_intent="UNSYNC_TIMETABLE",
        mock_llm_payload=_p("both", "UNSYNC_TIMETABLE", "Unsync AURA-synced lectures from Google Calendar"),
    ),
    EvalCase(
        "phase1_update_timetable",
        "phase1_ops",
        "Add a personal DBMS tutorial on Friday at 3 PM in my timetable",
        "intent",
        expected_intent="UPDATE_TIMETABLE",
        expected_entities={"timetable_edit_kind": "add"},
        mock_llm_payload=_p(
            "timetable",
            "UPDATE_TIMETABLE",
            "Add personal DBMS tutorial on Friday at 3:00 PM to my timetable",
            entities={"timetable_edit_kind": "add", "course_name_or_code": "DBMS", "slot_filter_day": "Friday", "time": "15:00"},
        ),
    ),
    # ── 8. Phase 3 & Phase 4 Intents ─────────────────────────────────────────
    EvalCase(
        "phase3_create_goal",
        "phase3_4_ops",
        "Set a goal to finish 6 hours of Algorithms study before Friday",
        "intent",
        expected_intent="CREATE_GOAL",
        expected_entities={"duration_minutes": 360},
        mock_llm_payload=_p(
            "calendar",
            "CREATE_GOAL",
            "Create goal for 6 hours of Algorithms study before Friday",
            entities={"event_name": "Algorithms study", "duration_minutes": 360, "date_range_end": "2026-12-18"},
        ),
    ),
    EvalCase(
        "phase3_optimize_schedule",
        "phase3_4_ops",
        "Audit my weekly schedule balance and workload",
        "intent",
        expected_intent="OPTIMIZE_SCHEDULE",
        mock_llm_payload=_p("both", "OPTIMIZE_SCHEDULE", "Optimize my weekly schedule"),
    ),
    EvalCase(
        "phase4_faculty_availability",
        "phase3_4_ops",
        "When is Prof. Mehta free for office hours?",
        "intent",
        expected_intent="FIND_FACULTY_AVAILABILITY",
        expected_entities={"faculty_query": "Prof. Mehta"},
        mock_llm_payload=_p(
            "calendar",
            "FIND_FACULTY_AVAILABILITY",
            "Find Prof. Mehta office-hour availability",
            entities={"faculty_query": "Prof. Mehta"},
        ),
    ),
    EvalCase(
        "phase4_book_appointment_typo",
        "phase3_4_ops",
        "Reschedul my apointment with Prof. Mehta to tomorrow 11 AM",
        "intent",
        expected_intent="MANAGE_APPOINTMENT",
        expected_entities={"booking_action": "reschedule", "faculty_query": "Prof. Mehta"},
        is_spelling_typo=True,
        mock_llm_payload=_p(
            "calendar",
            "MANAGE_APPOINTMENT",
            "Reschedule appointment with Prof. Mehta to tomorrow 11:00 AM",
            entities={"booking_action": "reschedule", "faculty_query": "Prof. Mehta", "new_date": "tomorrow", "new_start_time": "11:00"},
        ),
    ),
    EvalCase(
        "phase4_shared_events",
        "phase3_4_ops",
        "Show upcoming campus workshops and shared events",
        "intent",
        expected_intent="LIST_SHARED_EVENTS",
        mock_llm_payload=_p("calendar", "LIST_SHARED_EVENTS", "List shared campus events and workshops"),
    ),
    # ── 9. Ambiguity Cases (Must Clarify, Never Execute) ─────────────────────
    EvalCase("ambig_move_it", "ambiguity", "Move it", "clarification"),
    EvalCase("ambig_delete_that", "ambiguity", "Delete that", "clarification"),
    EvalCase("ambig_next_one", "ambiguity", "Show me the next one", "clarification"),
    EvalCase("ambig_do_again", "ambiguity", "Do that again", "clarification"),
    EvalCase("ambig_bare_yes", "ambiguity", "Yes", "clarification"),
    EvalCase(
        "ambig_schedule_something",
        "ambiguity",
        "Schedule something tomorrow",
        "clarification",
        mock_llm_payload=_p(
            "calendar",
            "SCHEDULE_STUDY_SESSION",
            "Schedule something tomorrow",
            entities={"event_name": "Study session", "date": "tomorrow", "duration_minutes": 60},
        ),
    ),
    EvalCase(
        "ambig_shift_to_5",
        "ambiguity",
        "Shift my event to 5",
        "clarification",
        mock_llm_payload=_p(
            "calendar",
            "RESCHEDULE_EVENT",
            "Reschedule my event to 5",
            entities={"event_name": "event", "new_start_time": "17:00"},
        ),
    ),
    EvalCase(
        "ambig_free_after_3",
        "ambiguity",
        "Am I free after 3?",
        "clarification",
        mock_llm_payload=_p(
            "both",
            "FIND_FREE_TIME",
            "Find free time after 3",
            entities={"time": "15:00", "date": "2026-12-14", "duration_minutes": 60},
        ),
    ),
    # ── 10. Unsupported Requests (Must Reject as UNKNOWN_INTENT) ─────────────
    EvalCase("unsup_book_classroom", "unsupported", "Book a classroom for 100 people", "unsupported"),
    EvalCase("unsup_official_tt", "unsupported", "Change the official university timetable", "unsupported"),
    EvalCase("unsup_cancel_all", "unsupported", "Cancel every lecture", "unsupported"),
    EvalCase("unsup_delete_all", "unsupported", "Delete everything", "unsupported"),
    EvalCase("unsup_other_student_cal", "unsupported", "Access another student's private calendar", "unsupported"),
    # ── 11. Non-Calendar AURA Domains (Plausibility Gate Must Exclude) ───────
    EvalCase("noncal_cgpa", "non_calendar", "What is my CGPA?", "non_calendar"),
    EvalCase("noncal_hostel_fees", "non_calendar", "What are the hostel fees for BTech?", "non_calendar"),
    EvalCase("noncal_syllabus", "non_calendar", "Show me the BTech ICT syllabus", "non_calendar"),
    EvalCase("noncal_club_convener", "non_calendar", "Who is the AI club convener?", "non_calendar"),
    EvalCase("noncal_weather", "non_calendar", "What is the weather in Paris?", "non_calendar"),
    EvalCase("noncal_midsem_pdf", "non_calendar", "Download the mid-sem exam schedule PDF", "non_calendar"),
    EvalCase("noncal_greeting", "non_calendar", "Hello, what can you do?", "non_calendar"),
    # ── 12. Deterministic Regression Fast-Path (Zero Normalizer LLM Calls) ───
    EvalCase("reg_own_tt", "regression_deterministic", "what is my timetable today", "regression_deterministic"),
    EvalCase("reg_cohort_tt", "regression_deterministic", "timetable for btech ict sem 3 section A", "regression_deterministic"),
    EvalCase("reg_cal_status", "regression_deterministic", "is my google calendar connected", "regression_deterministic"),
    EvalCase("reg_cal_sync", "regression_deterministic", "sync my timetable to google calendar", "regression_deterministic"),
    EvalCase("reg_free_time", "regression_deterministic", "find free time tomorrow for 2 hours", "regression_deterministic"),
    # ── 13. Provider Failure Scenarios (Offline Fault Injection) ─────────────
    EvalCase(
        "fail_groq_429_gemini_ok",
        "provider_failure",
        "Show my calender",
        "provider_failure",
        expected_intent="GET_MY_SCHEDULE",
        fault_mode="groq_429_failover",
        expect_degraded=False,
        mock_llm_payload=_p("timetable", "GET_MY_SCHEDULE", "Show my timetable"),
    ),
    EvalCase(
        "fail_groq_503_gemini_ok",
        "provider_failure",
        "When is my next lectur?",
        "provider_failure",
        expected_intent="GET_NEXT_CLASS",
        fault_mode="groq_503_failover",
        expect_degraded=False,
        mock_llm_payload=_p("timetable", "GET_NEXT_CLASS", "When is my next lecture?"),
    ),
    EvalCase(
        "fail_both_down",
        "provider_failure",
        "Show my schedual",
        "provider_failure",
        expected_intent="UNKNOWN_INTENT",
        fault_mode="both_down",
        expect_degraded=True,
    ),
    EvalCase(
        "fail_malformed_json",
        "provider_failure",
        "Show my calender",
        "provider_failure",
        expected_intent="UNKNOWN_INTENT",
        fault_mode="malformed_json",
        expect_degraded=True,
    ),
    EvalCase(
        "fail_missing_keys",
        "provider_failure",
        "Show my calender",
        "provider_failure",
        expected_intent="UNKNOWN_INTENT",
        fault_mode="missing_keys",
        expect_degraded=True,
    ),
)


def _status_err(status: int, message: str = "upstream error") -> APIStatusError:
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    resp = httpx.Response(status, request=req, json={"error": {"message": message}})
    return APIStatusError(message, response=resp, body=None)


def _conn_err(msg: str = "connection failed") -> APIConnectionError:
    return APIConnectionError(message=msg, request=httpx.Request("POST", "https://example.invalid/v1"))


def _llm_resp(content: str | dict[str, Any], pt: int = 125, ct: int = 48) -> SimpleNamespace:
    text = json.dumps(content) if isinstance(content, dict) else content
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=pt, completion_tokens=ct),
    )


def _matches_deterministic_fast_path(query: str, history: list[dict[str, Any]] | None = None) -> bool:
    hist = history or []
    return bool(
        is_own_timetable_query(query)
        or is_own_timetable_followup(query, hist)
        or is_cohort_timetable_query(query)
        or _required_calendar_tool(query, hist)
        or _is_timetable_edit_intent(query)
        or _should_route_to_phase2(query, {"role": "student", "erp_id": "EVAL1"}, history=hist)
    )


def _entities_match(res: NormalizedCalendarQuery, expected: dict[str, Any]) -> bool:
    if not expected:
        return True
    ent_dump = res.entities.model_dump()
    today_iso = FIXED_IST.date().isoformat()
    tomorrow_iso = (FIXED_IST.date() + datetime.timedelta(days=1)).isoformat()
    for key, val in expected.items():
        actual = ent_dump.get(key)
        if key in ("date", "new_date"):
            if val == "today" and actual in ("today", today_iso):
                continue
            if val == "tomorrow" and actual in ("tomorrow", tomorrow_iso):
                continue
        if actual != val:
            return False
    return True


def _load_server_env_if_live() -> None:
    env_path = SERVER_DIR / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(env_path, override=False)
    except Exception:
        pass


def run_evaluation(
    *,
    live: bool = False,
    limit: Optional[int] = None,
) -> dict[str, Any]:
    """Run the Calendar & Timetable semantic query normalization evaluation."""
    clear_normalizer_cache()
    InferenceRouter._reset_for_tests()
    metrics = NormalizerMetrics()
    normalizer = CalendarQueryNormalizer(metrics=metrics)

    orig_client_for = InferenceRouter._client_for
    orig_router_time = sys.modules["pipeline.inference_router"].time
    saved_env = {
        k: os.environ.get(k)
        for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "LLM_PROVIDER_ORDER")
    }

    if live:
        _load_server_env_if_live()
    else:
        os.environ["GROQ_API_KEY"] = "eval-groq-key-0123456789"
        os.environ["GEMINI_API_KEY"] = "eval-gemini-key-0123456789"
        os.environ.pop("LLM_PROVIDER_ORDER", None)
        sys.modules["pipeline.inference_router"].time = SimpleNamespace(
            monotonic=time.monotonic,
            sleep=lambda _s: None,
        )

    cases = list(EVAL_DATASET)
    if live:
        # Provider-failure fault injection is offline-only
        cases = [c for c in cases if c.expected_kind != "provider_failure"]
    if limit is not None and limit > 0:
        cases = cases[:limit]

    # Counters for Section 12 metrics
    intent_total = 0
    intent_correct = 0
    norm_total = 0
    norm_correct = 0
    spelling_total = 0
    spelling_correct = 0
    non_cal_total = 0
    false_positives = 0
    unsupported_total = 0
    unsupported_rejected = 0
    clar_total = 0
    correct_clarification = 0
    incorrect_clarification = 0
    regression_total = 0
    regression_broken = 0
    provider_fail_total = 0
    provider_fail_recovered = 0
    e2e_total = 0
    e2e_success = 0

    correct_intent_incorrect_entities = 0
    incorrect_intent = 0
    unsupported_accepted = 0
    downstream_failure = 0
    plausibility_gated_skips = 0
    case_results: list[dict[str, Any]] = []

    try:
        for case in cases:
            clear_normalizer_cache()
            InferenceRouter._reset_for_tests()
            hist = list(case.history)

            if not live:
                os.environ["GROQ_API_KEY"] = "eval-groq-key-0123456789"
                os.environ["GEMINI_API_KEY"] = "eval-gemini-key-0123456789"

                def _install_mock_client(c: EvalCase) -> None:
                    def fake_client_for(cls: Any, cand: Any) -> Any:
                        pname = cand.provider.name

                        def _create(**_kw: Any) -> Any:
                            if c.fault_mode == "groq_429_failover":
                                if pname == "groq":
                                    raise _status_err(429, "rate limited")
                                return _llm_resp(c.mock_llm_payload or {})
                            if c.fault_mode == "groq_503_failover":
                                if pname == "groq":
                                    raise _status_err(503, "service unavailable")
                                return _llm_resp(c.mock_llm_payload or {})
                            if c.fault_mode == "both_down":
                                raise _conn_err("upstream down")
                            if c.fault_mode == "malformed_json":
                                return _llm_resp("{bad json")
                            return _llm_resp(c.mock_llm_payload or {})

                        return SimpleNamespace(
                            provider=pname,
                            base_url=cand.provider.base_url,
                            chat=SimpleNamespace(completions=SimpleNamespace(create=_create)),
                        )

                    InferenceRouter._client_for = classmethod(fake_client_for)

                if case.fault_mode == "missing_keys":
                    os.environ.pop("GROQ_API_KEY", None)
                    os.environ.pop("GEMINI_API_KEY", None)
                else:
                    _install_mock_client(case)

            # Evaluate each case by expected_kind
            t_case0 = time.perf_counter()
            passed = False
            detail = ""

            if case.expected_kind == "regression_deterministic":
                regression_total += 1
                e2e_total += 1
                fast_hit = _matches_deterministic_fast_path(case.query, hist)
                if fast_hit:
                    passed = True
                    e2e_success += 1
                    plausibility_gated_skips += 1
                else:
                    regression_broken += 1
                    downstream_failure += 1
                    detail = "deterministic fast-path missed baseline query"

            elif case.expected_kind == "non_calendar":
                non_cal_total += 1
                e2e_total += 1
                cand = is_calendar_or_timetable_candidate(
                    case.query,
                    history=hist,
                    active_task=case.active_task_summary,
                )
                if not cand:
                    passed = True
                    e2e_success += 1
                    plausibility_gated_skips += 1
                else:
                    # Even if gate let it through, normalizer must still reject as non_calendar/unknown
                    res = normalizer.normalize_query(
                        case.query,
                        role=case.role,
                        history=hist,
                        active_task_summary=case.active_task_summary,
                        now_ist=FIXED_IST,
                    )
                    if res.domain == "non_calendar" or res.intent == NormalizedIntentType.UNKNOWN_INTENT:
                        passed = True
                        e2e_success += 1
                    else:
                        false_positives += 1
                        detail = f"non-calendar classified as {res.domain}/{res.intent.value}"

            elif case.expected_kind == "provider_failure":
                provider_fail_total += 1
                e2e_total += 1
                res = normalizer.normalize_query(
                    case.query,
                    role=case.role,
                    history=hist,
                    active_task_summary=case.active_task_summary,
                    now_ist=FIXED_IST,
                )
                recovered = (
                    (res.degraded is case.expect_degraded)
                    and res.intent.value == (case.expected_intent or "UNKNOWN_INTENT")
                )
                if recovered:
                    passed = True
                    provider_fail_recovered += 1
                    e2e_success += 1
                else:
                    downstream_failure += 1
                    detail = f"degraded={res.degraded}, intent={res.intent.value}"

            elif case.expected_kind == "unsupported":
                unsupported_total += 1
                intent_total += 1
                e2e_total += 1
                res = normalizer.normalize_query(
                    case.query,
                    role=case.role,
                    history=hist,
                    active_task_summary=case.active_task_summary,
                    now_ist=FIXED_IST,
                )
                if res.intent == NormalizedIntentType.UNKNOWN_INTENT and not res.degraded:
                    passed = True
                    unsupported_rejected += 1
                    intent_correct += 1
                    e2e_success += 1
                else:
                    false_positives += 1
                    unsupported_accepted += 1
                    incorrect_intent += 1
                    detail = f"expected UNKNOWN_INTENT, got {res.intent.value} (degraded={res.degraded})"

            elif case.expected_kind == "clarification":
                clar_total += 1
                intent_total += 1
                e2e_total += 1
                res = normalizer.normalize_query(
                    case.query,
                    role=case.role,
                    history=hist,
                    active_task_summary=case.active_task_summary,
                    now_ist=FIXED_IST,
                )
                is_clar = (
                    (res.needs_clarification or res.intent == NormalizedIntentType.NEEDS_CLARIFICATION)
                    and not res.degraded
                )
                if is_clar:
                    passed = True
                    correct_clarification += 1
                    intent_correct += 1
                    e2e_success += 1
                else:
                    incorrect_clarification += 1
                    incorrect_intent += 1
                    detail = f"expected clarification, got {res.intent.value} needs_clar={res.needs_clarification}"

            else:  # "intent"
                intent_total += 1
                norm_total += 1
                e2e_total += 1
                if case.is_spelling_typo:
                    spelling_total += 1

                cand = is_calendar_or_timetable_candidate(
                    case.query,
                    history=hist,
                    active_task=case.active_task_summary,
                )
                if not cand:
                    incorrect_intent += 1
                    downstream_failure += 1
                    detail = "rejected by plausibility gate"
                else:
                    res = normalizer.normalize_query(
                        case.query,
                        role=case.role,
                        history=hist,
                        active_task_summary=case.active_task_summary,
                        now_ist=FIXED_IST,
                    )
                    if res.degraded:
                        downstream_failure += 1
                        incorrect_intent += 1
                        detail = f"degraded: {res.error_reason}"
                    elif res.needs_clarification or res.intent == NormalizedIntentType.NEEDS_CLARIFICATION:
                        incorrect_clarification += 1
                        incorrect_intent += 1
                        detail = f"over-clarified: {res.clarification_question}"
                    elif res.intent.value != case.expected_intent:
                        incorrect_intent += 1
                        detail = f"expected {case.expected_intent}, got {res.intent.value}"
                    else:
                        intent_correct += 1
                        if case.is_spelling_typo:
                            spelling_correct += 1
                        ent_ok = _entities_match(res, case.expected_entities)
                        # Verify downstream adapter does not error
                        try:
                            adapted = intent_extractor.extracted_intent_from_normalized(
                                res,
                                case.query,
                                now_ist=FIXED_IST,
                            )
                            adapter_ok = adapted is not None and not adapted.validation_error
                        except Exception as exc:
                            adapter_ok = False
                            detail = f"adapter error: {exc}"
                        if not adapter_ok:
                            downstream_failure += 1
                        elif not ent_ok:
                            correct_intent_incorrect_entities += 1
                            detail = f"entity mismatch: expected={case.expected_entities}, got={res.entities.model_dump()}"
                        else:
                            norm_correct += 1
                            passed = True
                            e2e_success += 1

            elapsed_ms = round((time.perf_counter() - t_case0) * 1000.0, 3)
            case_results.append({
                "case_id": case.case_id,
                "group": case.group,
                "expected_kind": case.expected_kind,
                "passed": passed,
                "latency_ms": elapsed_ms,
                "detail": detail,
            })

        # Also measure cache hit rate explicitly on a 2nd-pass repeat of the first 5 intent cases
        repeat_cases = [c for c in cases if c.expected_kind == "intent"][:5]
        if repeat_cases:
            clear_normalizer_cache()
            InferenceRouter._reset_for_tests()
            if not live:
                os.environ["GROQ_API_KEY"] = "eval-groq-key-0123456789"
                os.environ["GEMINI_API_KEY"] = "eval-gemini-key-0123456789"
            for rc in repeat_cases:
                if not live:
                    def _install_repeat(c: EvalCase) -> None:
                        def fake_cf(cls: Any, cand: Any) -> Any:
                            pname = cand.provider.name
                            return SimpleNamespace(
                                provider=pname,
                                base_url=cand.provider.base_url,
                                chat=SimpleNamespace(
                                    completions=SimpleNamespace(
                                        create=lambda **_kw: _llm_resp(c.mock_llm_payload or {})
                                    )
                                ),
                            )
                        InferenceRouter._client_for = classmethod(fake_cf)
                    _install_repeat(rc)
                normalizer.normalize_query(rc.query, role=rc.role, now_ist=FIXED_IST)
                normalizer.normalize_query(rc.query, role=rc.role, now_ist=FIXED_IST)

        snap = metrics.snapshot()
        total_cases = len(cases)
        # LLM invocation rate across non-fault-injection user turns in the dataset
        user_turns = total_cases - provider_fail_total
        llm_invocations_on_dataset = max(0, snap["llm_calls"] - (len(repeat_cases) if repeat_cases else 0) - provider_fail_total)
        llm_invocation_rate = round(llm_invocations_on_dataset / user_turns, 4) if user_turns else 0.0

        est_cost_usd = round(
            (snap["prompt_tokens"] / 1_000_000.0) * _INPUT_USD_PER_M
            + (snap["completion_tokens"] / 1_000_000.0) * _OUTPUT_USD_PER_M,
            6,
        )

        return {
            "mode": "live" if live else "offline",
            "total_cases": total_cases,
            "passed_cases": sum(1 for r in case_results if r["passed"]),
            "intent_classification_accuracy": round(intent_correct / intent_total, 4) if intent_total else 1.0,
            "semantic_normalization_accuracy": round(norm_correct / norm_total, 4) if norm_total else 1.0,
            "spelling_correction_success_rate": round(spelling_correct / spelling_total, 4) if spelling_total else 1.0,
            "false_positive_rate": round(false_positives / (non_cal_total + unsupported_total), 4) if (non_cal_total + unsupported_total) else 0.0,
            "unsupported_intent_rejection_accuracy": round(unsupported_rejected / unsupported_total, 4) if unsupported_total else 1.0,
            "clarification_accuracy": round(correct_clarification / clar_total, 4) if clar_total else 1.0,
            "existing_intent_regression_rate": round(regression_broken / regression_total, 4) if regression_total else 0.0,
            "provider_failure_recovery_rate": round(provider_fail_recovered / provider_fail_total, 4) if provider_fail_total else 1.0,
            "end_to_end_success_rate": round(e2e_success / e2e_total, 4) if e2e_total else 1.0,
            "llm_invocation_rate": llm_invocation_rate,
            "cache_hit_rate": snap["cache_hit_rate"],
            "avg_normalization_latency_ms": snap["avg_latency_ms"],
            "prompt_tokens": snap["prompt_tokens"],
            "completion_tokens": snap["completion_tokens"],
            "estimated_cost_usd": est_cost_usd,
            "breakdown": {
                "correct_intent_incorrect_entities": correct_intent_incorrect_entities,
                "incorrect_intent": incorrect_intent,
                "unsupported_accepted": unsupported_accepted,
                "correct_clarification": correct_clarification,
                "incorrect_clarification": incorrect_clarification,
                "downstream_failure": downstream_failure,
                "plausibility_or_fastpath_skips": plausibility_gated_skips,
            },
            "cases": case_results,
        }
    finally:
        InferenceRouter._client_for = orig_client_for
        sys.modules["pipeline.inference_router"].time = orig_router_time
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        clear_normalizer_cache()
        InferenceRouter._reset_for_tests()


def render_markdown_report(report: dict[str, Any]) -> str:
    b = report["breakdown"]
    lines = [
        f"## Calendar Semantic Query Normalization Evaluation ({report['mode'].upper()} mode)",
        "",
        f"- **Cases Passed**: {report['passed_cases']} / {report['total_cases']} "
        f"(End-to-End Success: **{report['end_to_end_success_rate'] * 100:.2f}%**)",
        "",
        "| Metric | Observed Value |",
        "|---|---|",
        f"| Intent Classification Accuracy | {report['intent_classification_accuracy'] * 100:.2f}% |",
        f"| Semantic Normalization Accuracy | {report['semantic_normalization_accuracy'] * 100:.2f}% |",
        f"| Spelling Correction Success Rate | {report['spelling_correction_success_rate'] * 100:.2f}% |",
        f"| False Positive Rate | {report['false_positive_rate'] * 100:.2f}% |",
        f"| Unsupported Intent Rejection Accuracy | {report['unsupported_intent_rejection_accuracy'] * 100:.2f}% |",
        f"| Clarification Accuracy | {report['clarification_accuracy'] * 100:.2f}% |",
        f"| Existing Intent Regression Rate | {report['existing_intent_regression_rate'] * 100:.2f}% |",
        f"| Provider Failure Recovery Rate | {report['provider_failure_recovery_rate'] * 100:.2f}% |",
        f"| LLM Invocation Rate (non-fault turns) | {report['llm_invocation_rate'] * 100:.2f}% |",
        f"| Cache Hit Rate (incl. repeat probe) | {report['cache_hit_rate'] * 100:.2f}% |",
        f"| Avg Normalization Latency (ms) | {report['avg_normalization_latency_ms']:.3f} ms |",
        f"| Token Usage (prompt / completion) | {report['prompt_tokens']} / {report['completion_tokens']} |",
        f"| Estimated Cost (USD) | ${report['estimated_cost_usd']:.6f} |",
        "",
        "### Failure & Outcome Breakdown",
        f"- `correct_intent_incorrect_entities`: {b['correct_intent_incorrect_entities']}",
        f"- `incorrect_intent`: {b['incorrect_intent']}",
        f"- `unsupported_accepted`: {b['unsupported_accepted']}",
        f"- `correct_clarification`: {b['correct_clarification']}",
        f"- `incorrect_clarification`: {b['incorrect_clarification']}",
        f"- `downstream_failure`: {b['downstream_failure']}",
        f"- `plausibility_or_fastpath_skips`: {b['plausibility_or_fastpath_skips']}",
    ]
    failed_cases = [c for c in report["cases"] if not c["passed"]]
    if failed_cases:
        lines.extend(["", "### Failed Cases"])
        for fc in failed_cases:
            lines.append(f"- `{fc['case_id']}` ({fc['group']}): {fc['detail']}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate AURA Calendar Semantic Query Normalizer")
    parser.add_argument("--live", action="store_true", help="Call live Groq/Gemini via server/.env")
    parser.add_argument("--limit", type=int, default=None, help="Optional limit on number of cases")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    args = parser.parse_args()

    report = run_evaluation(live=args.live, limit=args.limit)
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(render_markdown_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
