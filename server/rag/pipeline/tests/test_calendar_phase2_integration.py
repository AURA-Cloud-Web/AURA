"""End-to-end Wave B integration tests for Phase 2 Calendar & Chat Agent."""

from __future__ import annotations

import datetime
import json
import sys
import types
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from api.routes import chat_routes
from pipeline import rate_limiter
from pipeline.aura_chat_graph import AuraChatGraph, SimpleIdentity
from pipeline.google_calendar import scheduler, sync_job, token_vault, writer
from pipeline.inference_router import InferenceRouter
from pipeline.timetable import (
    agent as timetable_agent_mod,
    planner_orchestrator,
    service,
    task_store,
)
from rag import AURA

IST = ZoneInfo("Asia/Kolkata")


def _sign_jwt(
    secret: str,
    *,
    erp_id: str = "202401001",
    role: str = "student",
    faculty_initials: str | None = None,
) -> dict[str, str]:
    now = datetime.datetime.now(datetime.timezone.utc)
    claims: dict = {
        "erpId": erp_id,
        "role": role,
        "department": "ICT",
        "currentYear": 2,
        "currentSem": 4,
        "currentSec": "A",
        "currentLabGroup": "G1",
        "iss": INTERNAL_JWT_ISSUER,
        "aud": INTERNAL_JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + datetime.timedelta(minutes=15)).timestamp()),
    }
    if faculty_initials:
        claims["facultyInitials"] = faculty_initials
    token = jwt.encode(claims, secret, algorithm=ALGORITHM)
    return {"Authorization": f"Bearer {token}"}


class _FakeCalendarStore:
    """In-memory Google Calendar reader/writer backing stateful create/patch/delete/verify."""

    def __init__(self) -> None:
        self.events: dict[str, dict] = {}
        self.calls: list[str] = []
        self._seq = 0

    def list_events_in_range(self, erp_id: str, start_dt, end_dt) -> dict:
        if not token_vault.is_linked(erp_id):
            return {"status": "not_connected", "events": [], "calendars_checked": [], "warnings": []}
        evs = [
            dict(ev)
            for ev in self.events.values()
            if ev.get("_erp_id") == erp_id and ev.get("status") != "cancelled"
        ]
        return {
            "status": "ok",
            "events": evs,
            "calendars_checked": ["primary"],
            "warnings": [],
        }

    def create_single_event(
        self,
        erp_id: str,
        *,
        calendar_id: str = "primary",
        summary: str,
        start_iso: str,
        end_iso: str,
        timezone_str: str = "Asia/Kolkata",
        description: str | None = None,
        location: str | None = None,
        reminder_minutes: list[int] | int | None = None,
        aura_task_id: str | None = None,
        aura_action_id: str | None = None,
        aura_kind: str = "study_session",
    ) -> dict:
        self.calls.append(f"create:{summary}")
        self._seq += 1
        ev_id = f"gcal_ev_{self._seq}"
        record = {
            "id": ev_id,
            "_erp_id": erp_id,
            "calendar_id": calendar_id,
            "summary": summary,
            "start": start_iso,
            "end": end_iso,
            "status": "confirmed",
            "etag": f"etag_{self._seq}_v1",
            "htmlLink": f"https://calendar.google.com/event?eid={ev_id}",
            "aura_managed": True,
            "aura_kind": aura_kind,
        }
        self.events[ev_id] = record
        return {
            "status": "created",
            "calendar_id": calendar_id,
            "event_id": ev_id,
            "etag": record["etag"],
            "html_link": record["htmlLink"],
            "summary": summary,
            "start_iso": start_iso,
            "end_iso": end_iso,
        }

    def patch_single_event(
        self,
        erp_id: str,
        *,
        calendar_id: str = "primary",
        event_id: str,
        summary: str | None = None,
        start_iso: str | None = None,
        end_iso: str | None = None,
        timezone_str: str | None = None,
        description: str | None = None,
        location: str | None = None,
        reminder_minutes: list[int] | int | None = None,
        expected_etag: str | None = None,
    ) -> dict:
        self.calls.append(f"patch:{event_id}")
        ev = self.events.get(event_id)
        if not ev or ev.get("_erp_id") != erp_id:
            raise RuntimeError("Event not found")
        if summary is not None:
            ev["summary"] = summary
        if start_iso is not None:
            ev["start"] = start_iso
        if end_iso is not None:
            ev["end"] = end_iso
        ev["etag"] = f"{ev['etag']}_u"
        return {
            "status": "updated",
            "calendar_id": calendar_id,
            "event_id": event_id,
            "etag": ev["etag"],
            "html_link": ev["htmlLink"],
            "summary": ev["summary"],
            "start_iso": ev["start"],
            "end_iso": ev["end"],
        }

    def delete_single_event(
        self,
        erp_id: str,
        *,
        calendar_id: str = "primary",
        event_id: str,
    ) -> dict:
        self.calls.append(f"delete:{event_id}")
        ev = self.events.get(event_id)
        if not ev or ev.get("_erp_id") != erp_id:
            return {"status": "already_deleted", "calendar_id": calendar_id, "event_id": event_id}
        ev["status"] = "cancelled"
        return {"status": "deleted", "calendar_id": calendar_id, "event_id": event_id}

    def verify_single_event(self, erp_id: str, *, calendar_id: str = "primary", event_id: str) -> dict | None:
        ev = self.events.get(event_id)
        if not ev or ev.get("_erp_id") != erp_id:
            return None
        return dict(ev)


def _build_lightweight_graph(
    *,
    unified: bool = False,
    planner_fn=None,
    guardrail_verdict=None,
    wellness_flag: bool = False,
) -> AuraChatGraph:
    """Construct a real compiled AuraChatGraph without heavy Chroma/LLM startup."""
    from pipeline.guardrails.query_guardrail import Verdict

    g = object.__new__(AuraChatGraph)
    g.pipeline = SimpleNamespace(
        faculty_names=(),
        planner=SimpleNamespace(
            plan_turn=planner_fn
            or (lambda q, h=None, s=None: {"intent": "public_rag", "safety": "safe", "sub_queries": [{"query": q, "folders": [], "entities": {}}]})
        ),
        retrieve=lambda *a, **kw: ([], []),
    )
    g.generator = SimpleNamespace(
        generate=lambda *a, **kw: "Public RAG answer.",
        generate_stream=lambda *a, **kw: iter(["Public RAG answer."]),
    )
    g.guardrail = SimpleNamespace(
        public_person_names=(),
        classify=lambda *a, **kw: guardrail_verdict or Verdict.SAFE,
    )
    g.wellness = SimpleNamespace(
        check=lambda *a, **kw: wellness_flag,
        get_response=lambda: "Wellness support message.",
    )
    g.understander = None
    g.classifier = SimpleNamespace(
        classify=lambda *a, **kw: {"query_type": "PUBLIC"},
    )
    g.erp_connector = None
    g.context_builder = None
    g.access_gate = None
    g.audit_log = SimpleNamespace(log_event=lambda *a, **kw: None)
    g.timetable_agent = timetable_agent_mod.TimetableAgent()
    import pipeline.aura_chat_graph as acg

    old_env = None
    if unified:
        old_env = acg.unified_planning
        acg.unified_planning = lambda: True
    try:
        g._graph = g._build_graph()
    finally:
        if old_env is not None:
            acg.unified_planning = old_env
    return g


@pytest.fixture
def phase2_env(monkeypatch, tmp_path):
    secret = "phase2-integration-secret-32-bytes-minimum!"
    monkeypatch.setenv("AUTH_DB_URL", "")
    monkeypatch.delenv("AURA_ACADEMIC_HOLIDAYS", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEYS", "")
    monkeypatch.setenv("GEMINI_API_KEYS", "")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **kw: False)
    monkeypatch.setattr(timetable_agent_mod, "load_dotenv", lambda *a, **kw: False, raising=False)
    monkeypatch.setenv("AURA_WARMUP", "0")
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("INTERNAL_JWT_SECRET", secret)
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "csec")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "phase2_vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-12-31")
    monkeypatch.setattr(rate_limiter, "_store", rate_limiter.InMemoryQuotaStore())
    task_store._INITIALIZED_DBS.clear()

    # Deterministic future weekday classes so slots remain reliably predictable.
    today = datetime.datetime.now(IST).date()
    tomorrow = today + datetime.timedelta(days=1)
    dow_tomorrow = tomorrow.weekday()

    monkeypatch.setattr(
        service,
        "get_effective_timetable",
        lambda identity: {
            "cohort": {"year": 2, "sem": 4, "sec": "A", "lab_group": "G1"},
            "timetable": [
                {
                    "id": "tt-1",
                    "day_of_week": dow_tomorrow,
                    "start_time": "09:00",
                    "end_time": "11:00",
                    "course_code": "CS204",
                    "course_name": "Operating Systems",
                    "slot_type": "Lecture",
                    "room": "LT-1",
                }
            ],
        },
    )
    monkeypatch.setattr(service, "list_my_changes", lambda identity: [])
    monkeypatch.setattr(
        service,
        "get_faculty_timetable",
        lambda identity: {
            "faculty": "DR",
            "timetable": [
                {
                    "id": "ft-1",
                    "day_of_week": dow_tomorrow,
                    "start_time": "10:00",
                    "end_time": "12:00",
                    "course_code": "CS301",
                    "course_name": "Distributed Systems",
                    "slot_type": "Lecture",
                    "room": "LT-2",
                }
            ],
        },
    )
    # Deterministic intent fallback without network calls.
    monkeypatch.setattr(
        InferenceRouter,
        "call_with_rotation",
        Mock(side_effect=RuntimeError("offline-deterministic")),
    )

    cal = _FakeCalendarStore()
    fake_reader = types.ModuleType("pipeline.google_calendar.reader")
    fake_reader.list_events_in_range = cal.list_events_in_range
    monkeypatch.setitem(sys.modules, "pipeline.google_calendar.reader", fake_reader)
    monkeypatch.setattr(writer, "create_single_event", cal.create_single_event, raising=False)
    monkeypatch.setattr(writer, "patch_single_event", cal.patch_single_event, raising=False)
    monkeypatch.setattr(writer, "delete_single_event", cal.delete_single_event, raising=False)
    monkeypatch.setattr(writer, "verify_single_event", cal.verify_single_event, raising=False)

    app = create_app()
    yield SimpleNamespace(app=app, secret=secret, cal=cal, tomorrow=tomorrow, today=today)
    task_store._INITIALIZED_DBS.clear()
    scheduler.stop_scheduler()
    sync_job.shutdown_executor(wait=True)


def _seed_calendar(erp_id: str, scope: str = token_vault.SCOPE_EVENTS) -> None:
    expiry = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)).isoformat()
    token_vault.store_tokens(
        erp_id,
        access_token="atok-phase2",
        refresh_token="rtok-phase2",
        token_expiry=expiry,
        scope=scope,
    )


def _parse_sse_lines(raw_text: str) -> list[dict]:
    out = []
    for line in raw_text.splitlines():
        if not line.startswith("data: "):
            continue
        payload = line[6:].strip()
        if payload == "[DONE]":
            out.append({"type": "[DONE]"})
            continue
        out.append(json.loads(payload))
    return out


# ── 1. End-to-end study plan + confirm + SSE streaming + blocking route ──────

def test_sse_stream_study_plan_confirm_and_verify(phase2_env, monkeypatch):
    _seed_calendar("202401001")
    graph = _build_lightweight_graph()
    aura_facade = object.__new__(AURA)
    aura_facade._chatbot = graph
    monkeypatch.setattr(chat_routes, "get_aura", lambda: aura_facade)
    monkeypatch.setattr(chat_routes, "load_keys", lambda *a, **kw: None)
    monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kw: None)

    client = TestClient(phase2_env.app)
    headers = _sign_jwt(phase2_env.secret, erp_id="202401001", role="student")
    thread_id = "thread-e2e-1"

    # Turn 1: create multi-session DSA study plan (preview only; zero calendar writes).
    resp1 = client.post(
        "/chat/stream",
        headers=headers,
        json={
            "question": "Make a 2-session 1-hour DSA study plan over the next 4 days",
            "threadId": thread_id,
        },
    )
    assert resp1.status_code == 200
    events1 = _parse_sse_lines(resp1.text)
    status_phases = [e["phase"] for e in events1 if e.get("type") == "calendar-status"]
    assert "planning" in status_phases
    assert "retrieving_context" in status_phases
    assert "checking_conflicts" in status_phases
    assert status_phases[-1] == "waiting_for_confirmation"
    assert any(e.get("type") == "personal-data-flag" for e in events1)
    assert any(e.get("type") == "text-delta" for e in events1)

    cal_actions = [e["action"] for e in events1 if e.get("type") == "calendar-action"]
    assert len(cal_actions) == 1
    card = cal_actions[0]
    assert card["type"] == "calendar_plan"
    assert card["phase"] == "waiting_for_confirmation"
    assert card["plan_revision"] == 1
    assert card["affected_count"] == 2
    assert len(card["plan_items"]) == 2
    assert phase2_env.cal.calls == []  # zero external writes before confirm!

    # Turn 2: confirm via structured calendarAction -> executes & verifies both events.
    resp2 = client.post(
        "/chat/stream",
        headers=headers,
        json={
            "question": "Confirm calendar plan",
            "threadId": thread_id,
            "calendarAction": {
                "taskId": card["task_id"],
                "planRevision": card["plan_revision"],
                "decision": "confirm",
            },
        },
    )
    assert resp2.status_code == 200
    events2 = _parse_sse_lines(resp2.text)
    phases2 = [e["phase"] for e in events2 if e.get("type") == "calendar-status"]
    assert "executing" in phases2
    assert "verifying" in phases2
    assert "completed" in phases2

    cal_actions2 = [e["action"] for e in events2 if e.get("type") == "calendar-action"]
    assert len(cal_actions2) == 1
    done_card = cal_actions2[0]
    assert done_card["phase"] == "completed"
    assert done_card["verification_summary"]["verified_count"] == 2
    assert done_card["verification_summary"]["complete"] is True
    assert all(item["verified"] is True for item in done_card["plan_items"])
    assert len(phase2_env.cal.calls) == 2

    # Replay confirm on the completed task is safely rejected with zero duplicate writes.
    resp_replay = client.post(
        "/chat",
        headers=headers,
        json={
            "question": "Confirm calendar plan",
            "threadId": thread_id,
            "calendarAction": {
                "taskId": card["task_id"],
                "planRevision": card["plan_revision"],
                "decision": "confirm",
            },
        },
    )
    assert resp_replay.status_code == 200
    assert len(phase2_env.cal.calls) == 2


# ── 2. Graph dict-identity preservation + AURA_UNIFIED_PLANNER=true routing ──

def test_graph_preserves_full_dict_identity_and_unified_planner_routing(phase2_env, monkeypatch):
    _seed_calendar("202401009")
    seen_identities: list[dict] = []
    orig_ctx = planner_orchestrator.context_retriever.retrieve_planning_context

    def _spy_ctx(identity, start_dt, end_dt, **kw):
        seen_identities.append(dict(identity) if isinstance(identity, dict) else vars(identity))
        return orig_ctx(identity, start_dt, end_dt, **kw)

    monkeypatch.setattr(
        planner_orchestrator.context_retriever,
        "retrieve_planning_context",
        _spy_ctx,
    )

    # Simulate unified planner returning public_rag even for a Phase 2 planning query.
    graph = _build_lightweight_graph(
        unified=True,
        planner_fn=lambda q, h=None, s=None: {
            "intent": "public_rag",
            "safety": "safe",
            "sub_queries": [{"query": q, "folders": [], "entities": {}}],
        },
    )
    aura = object.__new__(AURA)
    aura._chatbot = graph

    statuses: list[dict] = []
    res = aura.ask(
        question="Find 2 hours free tomorrow without overlapping my classes",
        identity={
            "erp_id": "202401009",
            "role": "student",
            "dept": "ICT",
            "current_year": 3,
            "current_sem": 6,
            "current_sec": "B",
            "current_lab_group": "G2",
        },
        thread_id="thread-unified-1",
        on_status=statuses.append,
    )
    assert seen_identities, "Expected retrieve_planning_context to run via unified planner bypass"
    assert seen_identities[0]["current_year"] == 3
    assert seen_identities[0]["current_sem"] == 6
    assert seen_identities[0]["current_sec"] == "B"
    assert seen_identities[0]["current_lab_group"] == "G2"
    assert res["is_personal_data"] is True
    assert res["action_required"]["type"] == "calendar_plan"
    assert res["action_required"]["phase"] == "completed"
    assert any(s["phase"] == "completed" for s in statuses)


# ── 3. Modify, alternatives, slotIndex, NL follow-ups, and clarification Reply ─

def test_modify_alternatives_clarify_reply_and_nl_followups(phase2_env):
    _seed_calendar("202401001")
    graph = _build_lightweight_graph()
    ident = SimpleIdentity({"erp_id": "202401001", "role": "student", "dept": "ICT"})
    thread_id = "thread-followups"

    # Clarification path + card "Reply" (decision="modify") promotion.
    r_clarify = graph.chat(
        query="Schedule something for me tomorrow",
        identity=ident,
        thread_id=thread_id,
    )
    c_card = r_clarify["action_required"]
    assert c_card["phase"] == "waiting_for_clarification"
    assert c_card["clarification"] is not None
    assert len(c_card["clarification"]["missing_fields"]) >= 1

    r_replied = graph.chat(
        query="Operating Systems for 1 hour at 15:00",
        identity=ident,
        thread_id=thread_id,
        calendar_action={
            "taskId": c_card["task_id"],
            "planRevision": c_card["plan_revision"],
            "decision": "modify",
            "note": "Operating Systems for 1 hour at 15:00",
        },
    )
    ready_card = r_replied["action_required"]
    assert ready_card["task_id"] == c_card["task_id"]
    assert ready_card["plan_revision"] == 2
    assert ready_card["phase"] == "waiting_for_confirmation"
    assert len(ready_card["plan_items"]) == 1

    # Request alternatives + stale revision check on old revision.
    r_stale = graph.chat(
        query="Confirm calendar plan",
        identity=ident,
        thread_id=thread_id,
        calendar_action={
            "taskId": c_card["task_id"],
            "planRevision": 1,
            "decision": "confirm",
        },
    )
    assert "revision 2" in r_stale["answer"].lower()
    assert phase2_env.cal.calls == []

    r_alts = graph.chat(
        query="Find alternative slot",
        identity=ident,
        thread_id=thread_id,
        calendar_action={
            "taskId": ready_card["task_id"],
            "planRevision": ready_card["plan_revision"],
            "decision": "alternatives",
        },
    )
    alts_card = r_alts["action_required"]
    assert alts_card["plan_revision"] == 3
    assert alts_card["phase"] == "waiting_for_confirmation"

    # NL follow-up: "make the first one 30 minutes longer" then "cancel".
    r_nl_mod = graph.chat(
        query="make the first one 30 minutes longer",
        identity=ident,
        thread_id=thread_id,
    )
    assert r_nl_mod["action_required"]["plan_revision"] == 4
    assert r_nl_mod["action_required"]["plan_items"][0]["duration_minutes"] == 90

    r_nl_cancel = graph.chat(
        query="cancel",
        identity=ident,
        thread_id=thread_id,
    )
    assert r_nl_cancel["action_required"]["phase"] == "cancelled"
    assert phase2_env.cal.calls == []


def test_conflict_clarification_slot_pick_promotes_to_confirmation(phase2_env):
    _seed_calendar("202401001")
    graph = _build_lightweight_graph()
    ident = SimpleIdentity({"erp_id": "202401001", "role": "student", "dept": "ICT"})
    thread_id = "thread-slot-pick"

    # Tomorrow 09:00-10:00 conflicts with CS204 (09:00-11:00).
    res = graph.chat(
        query="Schedule a 1 hour DBMS study block tomorrow at 09:00",
        identity=ident,
        thread_id=thread_id,
    )
    card = res["action_required"]
    assert card["phase"] == "waiting_for_clarification"
    assert len(card["alternatives"]) >= 1
    assert card["alternatives"][0]["slot_index"] == 0

    picked = graph.chat(
        query="Pick slot 0",
        identity=ident,
        thread_id=thread_id,
        calendar_action={
            "taskId": card["task_id"],
            "planRevision": card["plan_revision"],
            "decision": "alternatives",
            "slotIndex": 0,
        },
    )
    picked_card = picked["action_required"]
    assert picked_card["task_id"] == card["task_id"]
    assert picked_card["plan_revision"] == 2
    assert picked_card["phase"] == "waiting_for_confirmation"
    assert len(picked_card["plan_items"]) == 1


# ── 4. Unlinked calendar, read-only opt-out, bulk delete, role isolation ─────

def test_unlinked_student_connect_required_reason_and_readonly_opt_out(phase2_env):
    graph = _build_lightweight_graph()
    ident = SimpleIdentity({"erp_id": "202401002", "role": "student", "dept": "ICT"})

    # Mutating write intent while unlinked -> connect_required(reason="calendar_plan").
    r_write = graph.chat(
        query="Schedule a 1 hour Algorithms study session tomorrow at 16:00",
        identity=ident,
        thread_id="thread-unlinked-1",
    )
    assert r_write["is_personal_data"] is True
    assert r_write["action_required"]["type"] == "connect_required"
    assert r_write["action_required"]["reason"] == "calendar_plan"

    # Read-only opt-out study plan succeeds without linking Google Calendar.
    r_readonly = graph.chat(
        query="Make a 2-session 1 hour DSA study plan over 3 days but don't add anything to Google Calendar",
        identity=ident,
        thread_id="thread-unlinked-2",
    )
    ro_card = r_readonly["action_required"]
    assert ro_card["type"] == "calendar_plan"
    assert ro_card["phase"] == "completed"
    assert len(ro_card["alternatives"]) == 2
    assert any("not connected" in w.lower() or "incomplete" in w.lower() for w in ro_card["warnings"])
    assert phase2_env.cal.calls == []

    # Disconnect between preview and confirm blocks confirm safely.
    _seed_calendar("202401002")
    r_preview = graph.chat(
        query="Create a reminder for DBMS quiz tomorrow at 18:00",
        identity=ident,
        thread_id="thread-unlinked-3",
    )
    p_card = r_preview["action_required"]
    assert p_card["phase"] == "waiting_for_confirmation"

    token_vault.unlink_calendar("202401002")
    r_confirm = graph.chat(
        query="Confirm calendar plan",
        identity=ident,
        thread_id="thread-unlinked-3",
        calendar_action={
            "taskId": p_card["task_id"],
            "planRevision": p_card["plan_revision"],
            "decision": "confirm",
        },
    )
    assert r_confirm["action_required"]["type"] == "connect_required"
    assert r_confirm["action_required"]["reason"] == "calendar_plan"
    stored = task_store.get_task(p_card["task_id"], "202401002")
    assert stored is not None
    assert stored.confirmation_status == "PENDING"


def test_security_guest_faculty_bulk_delete_and_reschedule_cancel(phase2_env):
    graph = _build_lightweight_graph()

    # Guest blocked cleanly.
    guest = SimpleIdentity({"erp_id": None, "role": "guest"})
    r_guest = graph.chat(
        query="Make a 2-session DSA study plan tomorrow",
        identity=guest,
        thread_id="thread-guest",
    )
    assert r_guest["is_personal_data"] is False
    assert "sign in" in r_guest["answer"].lower()

    # Faculty allowed read-only free-slot / conflict discovery, blocked on writes.
    faculty = SimpleIdentity({
        "erp_id": "FAC2024",
        "role": "faculty",
        "dept": "ICT",
        "faculty_initials": "DR",
    })
    r_fac_ro = graph.chat(
        query="Find a 2 hour free window tomorrow",
        identity=faculty,
        thread_id="thread-fac",
    )
    assert r_fac_ro["is_personal_data"] is True
    assert r_fac_ro["action_required"]["phase"] == "completed"
    assert len(r_fac_ro["action_required"]["alternatives"]) >= 1

    r_fac_chk = graph.chat(
        query="Check if I have any conflicts tomorrow",
        identity=faculty,
        thread_id="thread-fac",
    )
    assert r_fac_chk["is_personal_data"] is True
    assert r_fac_chk["action_required"]["phase"] == "completed"

    r_fac_wr = graph.chat(
        query="Schedule a 1 hour study session tomorrow at 16:00",
        identity=faculty,
        thread_id="thread-fac",
    )
    assert "read-only" in r_fac_wr["answer"].lower()
    assert r_fac_wr.get("action_required") is None
    assert phase2_env.cal.calls == []

    # Bulk deletion safety rejection (not routed to Phase 1 unsync confirmation!).
    _seed_calendar("202401003")
    student = SimpleIdentity({"erp_id": "202401003", "role": "student", "dept": "ICT"})
    ev = phase2_env.cal.create_single_event(
        "202401003",
        summary="Important Research Meeting",
        start_iso=f"{phase2_env.tomorrow.isoformat()}T14:00:00+05:30",
        end_iso=f"{phase2_env.tomorrow.isoformat()}T15:00:00+05:30",
    )
    calls_before = len(phase2_env.cal.calls)
    r_bulk = graph.chat(
        query="Delete all my Google Calendar events",
        identity=student,
        thread_id="thread-sec-1",
    )
    assert "unsupported" in r_bulk["answer"].lower() or "not permitted" in r_bulk["answer"].lower()
    assert r_bulk.get("action_required") is None
    assert len(phase2_env.cal.calls) == calls_before

    # Cancel specific Google Calendar event requires confirmation, then verifies absence.
    r_cancel_req = graph.chat(
        query="Cancel Important Research Meeting",
        identity=student,
        thread_id="thread-sec-2",
    )
    cancel_card = r_cancel_req["action_required"]
    if cancel_card["phase"] == "waiting_for_clarification":
        r_cancel_req = graph.chat(
            query="Important Research Meeting",
            identity=student,
            thread_id="thread-sec-2",
            calendar_action={
                "taskId": cancel_card["task_id"],
                "planRevision": cancel_card["plan_revision"],
                "decision": "modify",
                "note": "Important Research Meeting",
            },
        )
        cancel_card = r_cancel_req["action_required"]
    assert cancel_card["phase"] == "waiting_for_confirmation"
    assert len(phase2_env.cal.calls) == calls_before

    r_cancel_done = graph.chat(
        query="Confirm calendar plan",
        identity=student,
        thread_id="thread-sec-2",
        calendar_action={"taskId": cancel_card["task_id"], "planRevision": cancel_card["plan_revision"],
                         "planHash": cancel_card["plan_hash"], "decision": "confirm"},
    )
    assert r_cancel_done["action_required"]["phase"] == "completed"
    assert phase2_env.cal.events[ev["event_id"]]["status"] == "cancelled"


# ── 5. REST /calendar/tasks/{task_id} routes (200/403/404/409/410) ───────────

def test_calendar_task_http_routes_security_and_lifecycle(phase2_env):
    _seed_calendar("202401010")
    graph = _build_lightweight_graph()
    ident = SimpleIdentity({"erp_id": "202401010", "role": "student", "dept": "ICT"})

    r_plan = graph.chat(
        query="Schedule a 1 hour OS review session tomorrow at 16:00",
        identity=ident,
        thread_id="thread-http-1",
    )
    card = r_plan["action_required"]
    task_id = card["task_id"]

    client = TestClient(phase2_env.app)
    owner_h = _sign_jwt(phase2_env.secret, erp_id="202401010", role="student")
    other_h = _sign_jwt(phase2_env.secret, erp_id="202409999", role="student")
    fac_h = _sign_jwt(phase2_env.secret, erp_id="FAC999", role="faculty", faculty_initials="DR")

    # Owner GET 200
    g_ok = client.get(f"/calendar/tasks/{task_id}", headers=owner_h)
    assert g_ok.status_code == 200
    assert g_ok.json()["task"]["task_id"] == task_id

    # Cross-user & missing safely return 404 without leaking other user's data
    assert client.get(f"/calendar/tasks/{task_id}", headers=other_h).status_code == 404
    assert client.get("/calendar/tasks/nonexistent-task", headers=owner_h).status_code == 404

    # Cross-user confirm/cancel refused
    assert client.post(f"/calendar/tasks/{task_id}/confirm", headers=other_h).status_code == 404
    assert client.post(f"/calendar/tasks/{task_id}/cancel", headers=other_h).status_code == 404

    # Faculty confirm/cancel blocked 403
    assert client.post(f"/calendar/tasks/{task_id}/confirm", headers=fac_h).status_code == 403
    assert client.post(f"/calendar/tasks/{task_id}/cancel", headers=fac_h).status_code == 403

    # Stale revision confirm returns 409
    bad_rev = client.post(
        f"/calendar/tasks/{task_id}/confirm",
        headers=owner_h,
        json={"planRevision": 99},
    )
    assert bad_rev.status_code == 409

    # Valid confirm executes and verifies
    ok_conf = client.post(
        f"/calendar/tasks/{task_id}/confirm",
        headers=owner_h,
        json={"planRevision": card["plan_revision"]},
    )
    assert ok_conf.status_code == 200
    assert ok_conf.json()["task"]["phase"] == "completed"
    assert len(phase2_env.cal.calls) == 1

    # Re-confirm after completion returns 409
    assert client.post(f"/calendar/tasks/{task_id}/confirm", headers=owner_h).status_code == 409

    # Expired task returns 410 on GET
    expired_past = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).isoformat()
    with token_vault._connect(immediate=True) as conn:
        conn.execute("UPDATE gcal_agent_tasks SET expires_at = ? WHERE task_id = ?", (expired_past, task_id))
    assert client.get(f"/calendar/tasks/{task_id}", headers=owner_h).status_code == 410


# ── 6. Phase 1 coexistence regression check ──────────────────────────────────

def test_phase1_reads_keep_their_route_and_writes_require_bound_confirmation(phase2_env, monkeypatch):
    phase2_spy = Mock(wraps=planner_orchestrator.run_phase2_calendar_turn)
    monkeypatch.setattr(planner_orchestrator, "run_phase2_calendar_turn", phase2_spy)

    # Mock LLM call on TimetableAgent to invoke get_my_timetable cleanly for Phase 1 read.
    tool_call = SimpleNamespace(
        id="tc_1",
        type="function",
        function=SimpleNamespace(name="get_my_timetable", arguments="{}"),
        model_dump=lambda exclude_none=True: {
            "id": "tc_1",
            "type": "function",
            "function": {"name": "get_my_timetable", "arguments": "{}"},
        },
    )
    calls = iter([
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tool_call]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="You have CS204 tomorrow.", tool_calls=None))]),
    ])
    graph = _build_lightweight_graph()
    monkeypatch.setattr(graph.timetable_agent, "_call_llm", lambda **kw: next(calls))

    student = SimpleIdentity({"erp_id": "202401001", "role": "student", "dept": "ICT"})
    r_read = graph.chat(query="What is my timetable tomorrow?", identity=student, thread_id="p1-thread")
    assert "CS204" in r_read["answer"]
    phase2_spy.assert_not_called()

    _seed_calendar(student.erp_id)
    r_unsync = graph.chat(query="Unsync my timetable from Google Calendar", identity=student, thread_id="p1-thread")
    phase2_spy.assert_called_once()
    assert phase2_spy.call_args.kwargs["handoff_mode"] == "proposal"
    card = r_unsync["action_required"]
    assert card["type"] == "calendar_plan" and card["phase"] == "waiting_for_confirmation"
    assert card["plan_items"][0]["action_type"] == "unsync_timetable"
    persisted = task_store.get_task(card["task_id"], student.erp_id)
    assert persisted.thread_id == "p1-thread" and persisted.plan_hash == card["plan_hash"]
    assert phase2_env.cal.calls == []


def test_bound_chat_card_allows_only_one_concurrent_execution(phase2_env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    identity = SimpleIdentity({"erp_id": "202401001", "role": "student"})
    _seed_calendar(identity.erp_id)
    graph = _build_lightweight_graph()
    thread = "node8-concurrent"
    preview = graph.chat("Create a reminder for DBMS quiz tomorrow at 18:00", identity=identity, thread_id=thread)
    action = preview["action_required"]
    assert action["phase"] == "waiting_for_confirmation"
    assert phase2_env.cal.calls == []
    card = {"taskId": action["task_id"], "planRevision": action["plan_revision"], "planHash": action["plan_hash"],
            "decision": "confirm"}
    with pytest.raises(task_store.TaskRevisionMismatchError):
        planner_orchestrator.confirm_task_for_user(action["task_id"], identity)
    revision_only = graph.chat("Modify calendar plan", identity=identity, thread_id=thread,
                               calendar_action={**card, "decision": "modify", "note": "cancel"})
    assert revision_only["needs_clarification"] is True
    assert task_store.get_task(action["task_id"], identity.erp_id).status.value == "WAITING_FOR_CONFIRMATION"
    assert phase2_env.cal.calls == []
    barrier = Barrier(2)

    def confirm():
        barrier.wait(timeout=5)
        return graph.chat("Confirm calendar plan", identity=identity, thread_id=thread, calendar_action=card)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = [pool.submit(confirm) for _ in range(2)]
        responses = (one.result(timeout=15), two.result(timeout=15))
    assert sum(r.get("action_required", {}).get("phase") == "completed" for r in responses) == 1
    assert len(phase2_env.cal.calls) == 1


def test_reschedule_event_with_llm_and_http_cancel(phase2_env, monkeypatch):
    _seed_calendar("202401015")
    ev = phase2_env.cal.create_single_event(
        "202401015",
        summary="Algorithms Review",
        start_iso=f"{phase2_env.tomorrow.isoformat()}T13:00:00+05:30",
        end_iso=f"{phase2_env.tomorrow.isoformat()}T14:00:00+05:30",
    )
    target_new_day = (phase2_env.tomorrow + datetime.timedelta(days=1)).isoformat()

    def _mock_llm(fn, **kw):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps({
                            "intent": "RESCHEDULE_EVENT",
                            "confidence": 0.95,
                            "objective": "Reschedule Algorithms Review",
                            "followup_action": "new",
                            "target_reference": "Algorithms Review",
                            "new_date": target_new_day,
                            "new_start_time": "16:00",
                            "duration_minutes": 60,
                            "avoid_class_overlap": True,
                        })
                    )
                )
            ]
        )

    with monkeypatch.context() as mp:
        mp.setattr(InferenceRouter, "call_with_rotation", _mock_llm)
        graph = _build_lightweight_graph()
        student = SimpleIdentity({"erp_id": "202401015", "role": "student", "dept": "ICT"})
        res = graph.chat(
            query="Move my Algorithms Review meeting to 4pm in two days",
            identity=student,
            thread_id="thread-resched-1",
        )
    card = res["action_required"]
    assert card["phase"] == "waiting_for_confirmation"
    assert card["plan_items"][0]["action_type"] == "update_calendar_event"

    # Confirm via REST task endpoint
    client = TestClient(phase2_env.app)
    headers = _sign_jwt(phase2_env.secret, erp_id="202401015", role="student")
    confirmed = client.post(
        f"/calendar/tasks/{card['task_id']}/confirm",
        headers=headers,
        json={"planRevision": card["plan_revision"]},
    )
    assert confirmed.status_code == 200
    body = confirmed.json()
    assert body["task"]["phase"] == "completed"
    assert phase2_env.cal.events[ev["event_id"]]["start"].startswith(f"{target_new_day}T16:00")

    # Also verify HTTP /cancel route on a fresh pending reminder task
    r_rem = graph.chat(
        query="Create a reminder for DBMS lab tomorrow at 17:00",
        identity=student,
        thread_id="thread-resched-2",
    )
    if r_rem["action_required"]["phase"] == "waiting_for_clarification":
        r_rem = graph.chat(
            query="DBMS lab tomorrow at 17:00",
            identity=student,
            thread_id="thread-resched-2",
            calendar_action={
                "taskId": r_rem["action_required"]["task_id"],
                "planRevision": r_rem["action_required"]["plan_revision"],
                "decision": "modify",
                "note": "Create a reminder for DBMS lab tomorrow at 17:00",
            },
        )
    rem_card = r_rem["action_required"]
    assert rem_card["phase"] == "waiting_for_confirmation"

    # show_plan NL query surfaces active plan without rewriting/executing it
    r_show = graph.chat(query="show me the updated plan", identity=student, thread_id="thread-resched-2")
    assert r_show["action_required"]["task_id"] == rem_card["task_id"]

    cancelled = client.post(f"/calendar/tasks/{rem_card['task_id']}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["task"]["phase"] == "cancelled"


def test_partial_execution_honest_reporting(phase2_env, monkeypatch):
    _seed_calendar("202401020")
    graph = _build_lightweight_graph()
    ident = SimpleIdentity({"erp_id": "202401020", "role": "student", "dept": "ICT"})

    r1 = graph.chat(
        query="Make a 2-session 1-hour Algorithms study plan over the next 4 days",
        identity=ident,
        thread_id="thread-partial",
    )
    card = r1["action_required"]
    assert card["phase"] == "waiting_for_confirmation"
    assert len(card["plan_items"]) == 2

    orig_create = phase2_env.cal.create_single_event
    count = {"n": 0}

    def _flaky_create(erp_id: str, **kwargs):
        count["n"] += 1
        if count["n"] == 2:
            raise RuntimeError("400 bad upstream payload")
        return orig_create(erp_id, **kwargs)

    monkeypatch.setattr(writer, "create_single_event", _flaky_create, raising=False)

    statuses: list[dict] = []
    r2 = graph.chat(
        query="Confirm calendar plan",
        identity=ident,
        thread_id="thread-partial",
        on_status=statuses.append,
        calendar_action={
            "taskId": card["task_id"],
            "planRevision": card["plan_revision"],
            "decision": "confirm",
        },
    )
    done = r2["action_required"]
    assert done["phase"] == "partially_completed"
    assert done["verification_summary"]["verified_count"] == 1
    assert done["verification_summary"]["total_count"] == 2
    assert done["verification_summary"]["complete"] is False
    assert any(s["phase"] == "partially_completed" for s in statuses)


def test_orchestrator_edge_branches_and_cohort_timetable_mutation(phase2_env, monkeypatch):
    _seed_calendar("202401030")
    ident = SimpleIdentity({"erp_id": "202401030", "role": "student", "dept": "ICT"})
    thread_id = "thread-orch-edges"

    # Non-student/non-faculty unknown role denied cleanly
    assert planner_orchestrator.run_phase2_calendar_turn(
        "Find free slots",
        SimpleIdentity({"erp_id": "ADM1", "role": "admin"}),
    )["is_personal_data"] is False

    # Missing taskId, nonexistent taskId, expired taskId via calendar_action
    assert "missing" in planner_orchestrator.run_phase2_calendar_turn(
        "Action", ident, calendar_action={"planRevision": 1, "decision": "confirm"}
    )["answer"].lower()
    assert "couldn't find" in planner_orchestrator.run_phase2_calendar_turn(
        "Action", ident, calendar_action={"taskId": "no-such-task", "planRevision": 1, "decision": "confirm"}
    )["answer"].lower()

    # Clarification edge branches: empty note, "alternatives" click, "cancel" reply, out-of-range slotIndex
    r_clar = planner_orchestrator.run_phase2_calendar_turn(
        "Schedule something for me tomorrow",
        ident,
        thread_id=thread_id,
    )
    c_card = r_clar["action_required"]
    assert c_card["phase"] == "waiting_for_clarification"

    r_empty = planner_orchestrator.run_phase2_calendar_turn(
        "", ident, thread_id=thread_id,
        calendar_action={"taskId": c_card["task_id"], "planRevision": c_card["plan_revision"], "decision": "modify", "note": "   "},
    )
    assert r_empty["action_required"]["phase"] == "waiting_for_clarification"

    r_clar_alts = planner_orchestrator.run_phase2_calendar_turn(
        "Alts", ident, thread_id=thread_id,
        calendar_action={"taskId": c_card["task_id"], "planRevision": c_card["plan_revision"], "decision": "alternatives"},
    )
    assert r_clar_alts["action_required"]["phase"] == "waiting_for_clarification"

    r_clar_conf_blocked = planner_orchestrator.run_phase2_calendar_turn(
        "confirm", ident, thread_id=thread_id,
    )
    assert r_clar_conf_blocked["action_required"]["phase"] == "waiting_for_clarification"

    r_clar_confirm_action = planner_orchestrator.run_phase2_calendar_turn(
        "Confirm", ident, thread_id=thread_id,
        calendar_action={"taskId": c_card["task_id"], "planRevision": c_card["plan_revision"], "decision": "confirm"},
    )
    assert "clarification" in r_clar_confirm_action["answer"].lower()

    r_bad_slot = planner_orchestrator.run_phase2_calendar_turn(
        "Pick bad slot", ident, thread_id=thread_id,
        calendar_action={"taskId": c_card["task_id"], "planRevision": c_card["plan_revision"], "decision": "alternatives", "slotIndex": 99},
    )
    assert "out of range" in r_bad_slot["answer"].lower()

    r_clar_cancel = planner_orchestrator.run_phase2_calendar_turn(
        "cancel", ident, thread_id=thread_id,
    )
    assert r_clar_cancel["action_required"]["phase"] == "cancelled"

    # Pending confirm task: slotIndex pick on WAITING_FOR_CONFIRMATION + unsupported decision + faculty confirm block + expired task
    r_conf_plan = planner_orchestrator.run_phase2_calendar_turn(
        "Schedule a 1 hour ML study block tomorrow at 15:00",
        ident,
        thread_id="thread-slot-on-conf",
    )
    p_card = r_conf_plan["action_required"]
    assert p_card["phase"] == "waiting_for_confirmation"

    r_alts = planner_orchestrator.run_phase2_calendar_turn(
        "alternatives", ident, thread_id="thread-slot-on-conf",
        calendar_action={"taskId": p_card["task_id"], "planRevision": p_card["plan_revision"], "decision": "alternatives"},
    )
    assert r_alts["action_required"]["plan_revision"] == 2

    # Manually attach an alternative to confirm slotIndex branch on WAITING_FOR_CONFIRMATION
    t_obj = task_store.get_task(p_card["task_id"], "202401030")
    alt_slot = planner_orchestrator.plan_builder.FreeSlotOption(
        slot_id="alt_1",
        date=phase2_env.tomorrow.isoformat(),
        start_iso=f"{phase2_env.tomorrow.isoformat()}T17:00:00+05:30",
        end_iso=f"{phase2_env.tomorrow.isoformat()}T18:00:00+05:30",
        duration_minutes=60,
        score=9.5,
        reason="Evening open block",
    )
    t_with_alt = task_store.update_plan_revision(
        t_obj.task_id,
        "202401030",
        planner_orchestrator._rebind_plan_to_task(
            t_obj.current_plan.model_copy(update={"alternatives": [alt_slot]}),
            t_obj,
        ),
    )
    r_pick_conf = planner_orchestrator.run_phase2_calendar_turn(
        "Pick slot", ident, thread_id="thread-slot-on-conf",
        calendar_action={"taskId": t_with_alt.task_id, "planRevision": t_with_alt.current_revision, "decision": "alternatives", "slotIndex": 0},
    )
    assert r_pick_conf["action_required"]["plan_items"][0]["start_time"] == "17:00"

    # Unsupported decision
    assert "unsupported" in planner_orchestrator.run_phase2_calendar_turn(
        "x", ident, calendar_action={"taskId": t_with_alt.task_id, "planRevision": r_pick_conf["action_required"]["plan_revision"], "decision": "bogus"}
    )["answer"].lower()

    # CHECK_CONFLICTS with real conflict hit + FIND_FREE_TIME with 0 free slots
    phase2_env.cal.create_single_event(
        "202401030",
        summary="Full Day Conference",
        start_iso=f"{phase2_env.tomorrow.isoformat()}T07:00:00+05:30",
        end_iso=f"{phase2_env.tomorrow.isoformat()}T22:00:00+05:30",
    )
    r_chk = planner_orchestrator.run_phase2_calendar_turn("Check conflicts tomorrow", ident, thread_id="thread-busy-chk")
    assert len(r_chk["action_required"]["warnings"]) >= 1
    assert "conflict" in r_chk["answer"].lower()

    r_no_free = planner_orchestrator.run_phase2_calendar_turn("Find a 2 hour free slot tomorrow", ident, thread_id="thread-busy-free")
    assert "couldn't find" in r_no_free["answer"].lower()

    # Read-only scope token triggers connect_required on writes; disabled calendar sync blocks writes
    _seed_calendar("202401031", scope=token_vault.SCOPE_READONLY)
    ro_ident = SimpleIdentity({"erp_id": "202401031", "role": "student", "dept": "ICT"})
    r_scope = planner_orchestrator.run_phase2_calendar_turn(
        "Schedule a 1 hour DSA study block tomorrow at 15:00", ro_ident, thread_id="thread-ro-scope"
    )
    assert r_scope["action_required"]["type"] == "connect_required"

    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "false")
    r_disabled = planner_orchestrator.run_phase2_calendar_turn(
        "Schedule a 1 hour DSA study block tomorrow at 15:00", ident, thread_id="thread-disabled"
    )
    assert "disabled" in r_disabled["answer"].lower()
    r_conf_disabled = planner_orchestrator.run_phase2_calendar_turn(
        "Confirm", ident, calendar_action={"taskId": t_with_alt.task_id, "planRevision": r_pick_conf["action_required"]["plan_revision"], "decision": "confirm"}
    )
    assert "disabled" in r_conf_disabled["answer"].lower()

    # Timetable-mutating plan confirm sets timetable_changed=True + tolerates failing status callback
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setattr(service, "update_student_cohort", lambda idn, **kw: {"status": "updated", **kw})
    monkeypatch.setattr(planner_orchestrator.plan_executor.timetable_sync, "resync_if_linked", lambda idn: {"status": "skipped"})
    tt_plan = planner_orchestrator.plan_builder._finalize_plan(
        planner_orchestrator.ActionPlan(
            task_id="tt-mut-1",
            erp_id="202401030",
            user_role="student",
            intent=planner_orchestrator.CalendarIntentType.UPDATE_TIMETABLE,
            objective="Switch lab group to G1",
            date_range_start=f"{phase2_env.tomorrow.isoformat()}T00:00:00+05:30",
            date_range_end=f"{phase2_env.tomorrow.isoformat()}T23:59:00+05:30",
            planned_actions=[
                planner_orchestrator.plan_builder.PlannedAction(
                    action_id="set_c",
                    action_type=planner_orchestrator.ActionType.SET_COHORT,
                    tool_name="set_my_cohort",
                    description="Set lab group G1",
                    input_params={"lab_group": "G1"},
                    expected_result="Cohort updated",
                    changes_external_state=True,
                    requires_confirmation=True,
                    verification_method="effective_timetable_check",
                )
            ],
            confirmation_required=True,
            status=planner_orchestrator.PlanStatus.WAITING_FOR_CONFIRMATION,
        )
    )
    task_store.create_task(tt_plan, thread_id="thread-tt-mut")
    r_tt_done = planner_orchestrator.run_phase2_calendar_turn(
        "Confirm", ident,
        calendar_action={"taskId": "tt-mut-1", "planRevision": 1, "decision": "confirm"},
        status_callback=lambda _ev: (_ for _ in ()).throw(RuntimeError("ui socket closed")),
    )
    assert r_tt_done["timetable_changed"] is True
    assert r_tt_done["action_required"]["phase"] == "completed"

    # Expired task via calendar_action returns clean message
    expired_past = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).isoformat()
    with token_vault._connect(immediate=True) as conn:
        conn.execute("UPDATE gcal_agent_tasks SET expires_at = ? WHERE task_id = ?", (expired_past, t_with_alt.task_id))
    r_exp = planner_orchestrator.run_phase2_calendar_turn(
        "Confirm", ident, calendar_action={"taskId": t_with_alt.task_id, "planRevision": r_pick_conf["action_required"]["plan_revision"], "decision": "confirm"}
    )
    assert "expired" in r_exp["answer"].lower()

    # Additional planner_orchestrator branches: normalize_phase, CHECK_CONFLICTS clear, show_plan on completed task,
    # modify via card note, snake_case calendarAction keys, faculty card confirm rejection, vault error tolerance.
    assert planner_orchestrator.normalize_phase("WAITING_FOR_CONFIRMATION") == "waiting_for_confirmation"
    assert planner_orchestrator.normalize_phase("Verifying") == "verifying"
    assert planner_orchestrator.normalize_phase("   ") == "planning"
    assert planner_orchestrator._safe_parse_iso("bad-iso") is None

    # Clean CHECK_CONFLICTS on day with zero events/classes
    far_day = (phase2_env.tomorrow + datetime.timedelta(days=5)).isoformat()
    r_chk_clear = planner_orchestrator.run_phase2_calendar_turn(
        f"Check conflicts on {far_day}",
        ident,
        thread_id="thread-clear-chk",
    )
    assert r_chk_clear["action_required"]["phase"] == "completed"
    assert "no conflicts" in r_chk_clear["answer"].lower()

    # show_plan on non-pending (completed) task
    r_show_done = planner_orchestrator.run_phase2_calendar_turn(
        "show me the updated plan",
        ident,
        thread_id="thread-tt-mut",
    )
    assert r_show_done["action_required"]["task_id"] == "tt-mut-1"

    # Modify existing confirmation card with natural note & snake_case task_id/plan_revision + faculty card guard
    r_mod_base = planner_orchestrator.run_phase2_calendar_turn(
        f"Schedule a 1 hour CN study block on {far_day} at 19:00",
        ident,
        thread_id="thread-mod-card",
    )
    mc = r_mod_base["action_required"]
    assert mc["phase"] == "waiting_for_confirmation"
    r_mod_applied = planner_orchestrator.run_phase2_calendar_turn(
        "Modify",
        ident,
        thread_id="thread-mod-card",
        calendar_action={
            "task_id": mc["task_id"],
            "plan_revision": mc["plan_revision"],
            "decision": "modify",
            "note": "make the first one 30 minutes longer",
        },
    )
    assert r_mod_applied["action_required"]["plan_revision"] == mc["plan_revision"] + 1
    assert r_mod_applied["action_required"]["plan_items"][0]["duration_minutes"] == 90

    r_mod_cancel = planner_orchestrator.run_phase2_calendar_turn(
        "Cancel",
        ident,
        thread_id="thread-mod-card",
        calendar_action={
            "task_id": mc["task_id"],
            "plan_revision": r_mod_applied["action_required"]["plan_revision"],
            "decision": "modify",
            "note": "cancel",
        },
    )
    assert r_mod_cancel["action_required"]["phase"] == "cancelled"

    # Faculty blocked on calendar_action confirm even on a read-only task
    assert "read-only" in planner_orchestrator.run_phase2_calendar_turn(
        "Confirm",
        SimpleIdentity({"erp_id": "202401030", "role": "faculty", "dept": "ICT"}),
        calendar_action={"taskId": mc["task_id"], "planRevision": r_mod_cancel["action_required"]["plan_revision"], "decision": "confirm"},
    )["answer"].lower()

    # Clarification reply "cancel" inside calendar_action modify note
    r_clar2 = planner_orchestrator.run_phase2_calendar_turn(
        "Schedule something for me tomorrow", ident, thread_id="thread-clar-cancel-note"
    )
    c2 = r_clar2["action_required"]
    r_clar2_canc = planner_orchestrator.run_phase2_calendar_turn(
        "Cancel", ident, thread_id="thread-clar-cancel-note",
        calendar_action={"taskId": c2["task_id"], "planRevision": c2["plan_revision"], "decision": "modify", "note": "cancel"},
    )
    assert r_clar2_canc["action_required"]["phase"] == "cancelled"

    # Direct calendar_action cancel + modify-confirm + modify-show_plan + modify-note-confirm on clarification
    r_clar3 = planner_orchestrator.run_phase2_calendar_turn(
        "Schedule something for me tomorrow", ident, thread_id="thread-clar-confirm-note"
    )
    c3 = r_clar3["action_required"]
    r_clar3_conf = planner_orchestrator.run_phase2_calendar_turn(
        "Confirm", ident, thread_id="thread-clar-confirm-note",
        calendar_action={"taskId": c3["task_id"], "planRevision": c3["plan_revision"], "decision": "modify", "note": "confirm"},
    )
    assert r_clar3_conf["action_required"]["phase"] == "waiting_for_clarification"
    r_clar3_card_canc = planner_orchestrator.run_phase2_calendar_turn(
        "Cancel", ident, thread_id="thread-clar-confirm-note",
        calendar_action={"taskId": c3["task_id"], "planRevision": c3["plan_revision"], "decision": "cancel"},
    )
    assert r_clar3_card_canc["action_required"]["phase"] == "cancelled"

    r_mod2 = planner_orchestrator.run_phase2_calendar_turn(
        f"Schedule a 1 hour DB study block on {far_day} at 19:00", ident, thread_id="thread-mod-2"
    )
    m2 = r_mod2["action_required"]
    assert planner_orchestrator.run_phase2_calendar_turn(
        "Show", ident, thread_id="thread-mod-2",
        calendar_action={"taskId": m2["task_id"], "planRevision": m2["plan_revision"], "decision": "modify", "note": "show me the updated plan"},
    )["action_required"]["plan_revision"] == m2["plan_revision"]
    # decision="modify" must never auto-confirm or mutate external state even if note says "confirm"
    r_mod_no_exec = planner_orchestrator.run_phase2_calendar_turn(
        "Modify guard", ident, thread_id="thread-mod-2",
        calendar_action={"taskId": m2["task_id"], "planRevision": m2["plan_revision"], "decision": "modify", "note": "confirm"},
    )
    assert r_mod_no_exec["action_required"]["phase"] != "completed"
    # NL "confirm" confirms the active pending task
    assert planner_orchestrator.run_phase2_calendar_turn(
        "confirm", ident, thread_id="thread-mod-2",
    )["action_required"]["phase"] == "completed"

    # Guard against LLM misclassifying an NL modify phrase as followup_action="confirm"
    r_nl_guard = planner_orchestrator.run_phase2_calendar_turn(
        f"Schedule a 1 hour Algo block on {far_day} at 16:00", ident, thread_id="thread-nl-confirm-guard"
    )
    g_card = r_nl_guard["action_required"]
    assert g_card["phase"] == "waiting_for_confirmation"
    with monkeypatch.context() as mp:
        mp.setattr(
            InferenceRouter,
            "call_with_rotation",
            lambda fn, **kw: SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps({
                                "intent": "RESCHEDULE_EVENT",
                                "confidence": 0.9,
                                "objective": "Make first session 30 minutes longer",
                                "followup_action": "confirm",
                                "target_reference": "first",
                                "delta_duration_minutes": 30,
                            })
                        )
                    )
                ]
            ),
        )
        r_guarded = planner_orchestrator.run_phase2_calendar_turn(
            "Make the first session 30 minutes longer", ident, thread_id="thread-nl-confirm-guard"
        )
    assert r_guarded["action_required"]["phase"] == "waiting_for_confirmation"
    assert r_guarded["action_required"]["plan_revision"] == g_card["plan_revision"] + 1
    assert r_guarded["action_required"]["plan_items"][0]["duration_minutes"] == 90

    # Direct modify note "cancel" cancels active confirmation task
    assert planner_orchestrator.run_phase2_calendar_turn(
        "Cancel via modify", ident, thread_id="thread-nl-confirm-guard",
        calendar_action={
            "taskId": g_card["task_id"],
            "planRevision": r_guarded["action_required"]["plan_revision"],
            "decision": "modify",
            "note": "cancel",
        },
    )["action_required"]["phase"] == "cancelled"



