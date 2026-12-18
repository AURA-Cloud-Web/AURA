"""Phase 4 Wave 2 tests: FastMCP role/confirm gates, multi-turn chat booking, executor atomicity & monitoring."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from zoneinfo import ZoneInfo

from mcp_servers import gcal_server
from pipeline.google_calendar import token_vault
from pipeline.timetable import (
    availability_service,
    booking_service,
    booking_store,
    calendar_mcp_client,
    directory_service,
    goal_monitor,
    intent_extractor,
    notification_coordinator,
    plan_builder,
    plan_executor,
    plan_verifier,
    planner_orchestrator,
    service,
    shared_events_service,
    task_store,
)
from pipeline.timetable.agent import TimetableAgent, _should_route_to_phase2
from pipeline.timetable.booking_schemas import DirectoryParticipant
from pipeline.timetable.planning_schemas import (
    ActionExecutionOutcome,
    ActionPlan,
    ActionType,
    CalendarIntentType,
    PlanStatus,
    PlannedAction,
)
from pipeline.timetable.task_store import TaskStateError

IST = ZoneInfo("Asia/Kolkata")
# Always compute a Wednesday 7–14 days in the future so it falls in "next week" and inside default 30-day policy horizon.
_TODAY_IST = datetime.now(IST).date()
_NEXT_MON = _TODAY_IST + timedelta(days=((0 - _TODAY_IST.weekday()) % 7 or 7))
FUTURE_MON = _NEXT_MON
FUTURE_WED = _NEXT_MON + timedelta(days=2)
FIXED_NOW = datetime(_NEXT_MON.year, _NEXT_MON.month, _NEXT_MON.day, 9, 0, tzinfo=IST) - timedelta(days=1)


@pytest.fixture()
def isolated_env(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    db_path = tmp_path / "phase4_w2_chat.db"
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_path))
    monkeypatch.setattr(calendar_mcp_client, "_discovered", None)
    monkeypatch.setattr(calendar_mcp_client, "_last_discovered_at", None)
    return db_path


def _seed_directory(monkeypatch):
    fac_mehta = DirectoryParticipant(
        erp_id="FAC_MEHTA",
        role="faculty",
        display_name="Prof. Rajesh Mehta",
        email="rajesh.mehta@dau.ac.in",
        department="ICT",
        faculty_initials="RM",
        courses_taught=["IT301"],
        has_office_hours=True,
    )
    fac_sharma = DirectoryParticipant(
        erp_id="FAC_SHARMA",
        role="faculty",
        display_name="Prof. A. Sharma",
        email="a.sharma@dau.ac.in",
        department="ICT",
        faculty_initials="AS",
        courses_taught=["IT302"],
        has_office_hours=True,
    )
    stu_ananya = DirectoryParticipant(
        erp_id="STU_ANANYA",
        role="student",
        display_name="Ananya Patel",
        email="ananya@dau.ac.in",
        department="ICT",
    )
    stu_me = DirectoryParticipant(
        erp_id="202401001",
        role="student",
        display_name="Meet Student",
        email="meet@dau.ac.in",
        department="ICT",
    )
    all_people = [fac_mehta, fac_sharma, stu_ananya, stu_me]
    by_id = {p.erp_id: p for p in all_people}

    def fake_resolve_fac(query: str, *, requester_identity=None, allow_ambiguous: bool = False):
        q = (query or "").lower()
        name_tokens = [tok.strip(".") for tok in q.split() if len(tok.strip(".")) > 2 and tok.strip(".") not in {"prof", "professor", "dr"}]
        matches = [
            p
            for p in (fac_mehta, fac_sharma)
            if q in p.erp_id.lower()
            or q in p.display_name.lower()
            or (p.faculty_initials and q == p.faculty_initials.lower())
            or any(tok in p.display_name.lower() for tok in name_tokens)
        ]
        if not matches:
            raise directory_service.ParticipantNotFoundError(f"No faculty matching '{query}'.")
        if len(matches) > 1 and allow_ambiguous:
            return matches
        return matches[0]

    def fake_resolve_one(query: str, *, requester_identity=None):
        q = (query or "").strip()
        if q in by_id:
            return by_id[q]
        ql = q.lower()
        q_tokens = [tok.strip(".") for tok in ql.split() if len(tok.strip(".")) > 2]
        for p in all_people:
            dl = p.display_name.lower()
            if ql in dl or (p.email and ql == p.email.lower()) or (q_tokens and all(t in dl for t in q_tokens)):
                return p
        raise directory_service.ParticipantNotFoundError(f"No user matching '{query}'.")

    def fake_resolve_many(requester_identity, queries):
        return [fake_resolve_one(q, requester_identity=requester_identity) for q in queries]

    monkeypatch.setattr(directory_service, "resolve_faculty", fake_resolve_fac)
    monkeypatch.setattr(directory_service, "resolve_participant", fake_resolve_one)
    monkeypatch.setattr(directory_service, "resolve_participants", fake_resolve_many)
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda _req, _fid: (True, "erp_shared_course"))
    monkeypatch.setattr(service, "get_effective_timetable", lambda _ident: {"timetable": [], "cohort": {}})
    monkeypatch.setattr(service, "get_faculty_timetable", lambda _ident: {"timetable": [], "cohort": {}})

    # Seed published Wednesday & Thursday office hours for Prof. Mehta
    booking_store.replace_faculty_rules(
        "FAC_MEHTA",
        [
            {
                "rule_kind": "recurring_office_hours",
                "day_of_week": 2,  # Wednesday
                "start_time": "14:00",
                "end_time": "16:30",
                "slot_duration_minutes": 30,
                "location": "FB-204",
                "auto_confirm_office_hours": True,
                "is_active": True,
            },
            {
                "rule_kind": "recurring_office_hours",
                "day_of_week": 3,  # Thursday
                "start_time": "10:00",
                "end_time": "12:00",
                "slot_duration_minutes": 30,
                "location": "FB-204",
                "is_active": True,
            },
        ],
    )
    return by_id


def _student(erp_id: str = "202401001") -> dict:
    return {"erp_id": erp_id, "role": "student", "email": f"{erp_id}@dau.ac.in", "full_name": "Meet Student", "dept": "ICT"}


def _faculty(erp_id: str = "FAC_MEHTA") -> dict:
    return {"erp_id": erp_id, "role": "faculty", "email": f"{erp_id.lower()}@dau.ac.in", "full_name": "Prof. Rajesh Mehta", "dept": "ICT"}


# ── §9E: MCP Role Gates, Confirm Gates & _identity Fix ───────────────────────


def test_phase4_mcp_tools_role_gates_and_confirm_enforcement(isolated_env, monkeypatch):
    _seed_directory(monkeypatch)

    # Phase 1 and Phase 2 role helpers remain strictly intact
    assert {t.name for t in calendar_mcp_client.calendar_mcp_tools_for_role("student")} == {
        "calendar_status",
        "preview_timetable_sync",
        "sync_timetable_to_calendar",
        "unsync_timetable_from_calendar",
    }
    assert calendar_mcp_client.calendar_mcp_tools_for_role("faculty") == []
    assert len(calendar_mcp_client.phase2_calendar_mcp_tools_for_role("student")) == 8
    assert {t.name for t in calendar_mcp_client.phase2_calendar_mcp_tools_for_role("faculty")} == {
        "calendar_status",
        "calendar_list_events",
    }

    # Phase 4 role filtering + schema stripping (no erp_id or confirm exposed to LLM)
    p4_stu = calendar_mcp_client.phase4_calendar_mcp_tools_for_role("student")
    p4_fac = calendar_mcp_client.phase4_calendar_mcp_tools_for_role("faculty")
    p4_adm = calendar_mcp_client.phase4_calendar_mcp_tools_for_role("admin")
    assert len(p4_stu) == 9
    assert len(p4_fac) == 9
    assert len(p4_adm) == 9
    assert calendar_mcp_client.phase4_calendar_mcp_tools_for_role("guest") == []
    for t in p4_stu:
        props = t.parameters.get("properties", {})
        assert "erp_id" not in props
        assert "confirm" not in props

    # _identity resolves real faculty role instead of hardcoding student
    assert gcal_server._identity("FAC_MEHTA")["role"] == "faculty"
    assert gcal_server._identity("UNKNOWN_ID")["role"] == "student"

    # Guest blocked + unknown tool + missing erp_id
    assert calendar_mcp_client.execute_phase4_mcp_tool("no_such_tool", {}, _student())["error"] == "unknown_tool"
    assert calendar_mcp_client.execute_phase4_mcp_tool("get_booking_status", {}, {"role": "guest", "erp_id": "G1"})["error"] == "forbidden_role"
    assert calendar_mcp_client.execute_phase4_mcp_tool("get_booking_status", {}, {"role": "student"})["error"] == "missing_erp_id"

    # Read / propose flow works via MCP client, write tools enforce confirm=True
    avail = calendar_mcp_client.execute_phase4_mcp_tool(
        "get_faculty_availability",
        {"faculty_query_or_erp_id": "FAC_MEHTA", "start_date": FUTURE_WED.isoformat()},
        _student(),
    )
    assert avail["status"] == "ok" and len(avail["slots"]) >= 1

    start_iso = f"{FUTURE_WED.isoformat()}T14:00:00+05:30"
    end_iso = f"{FUTURE_WED.isoformat()}T14:30:00+05:30"

    # Direct MCP server mutating calls without confirm=True return confirmation_required
    assert gcal_server.confirm_appointment("FAC_MEHTA", "bkg_1")["status"] == "confirmation_required"
    assert gcal_server.reschedule_appointment("202401001", "bkg_1", start_iso, end_iso)["status"] == "confirmation_required"
    assert gcal_server.cancel_appointment("202401001", "bkg_1")["status"] == "confirmation_required"
    assert gcal_server.create_group_meeting("202401001", "Grp", start_iso, end_iso, ["STU_ANANYA"])["status"] == "confirmation_required"

    # Propose appointment via MCP client
    prop = calendar_mcp_client.execute_phase4_mcp_tool(
        "propose_appointment",
        {
            "title": "BTP Check-in",
            "start_at": start_iso,
            "end_at": end_iso,
            "host_query": "FAC_MEHTA",
            "create_meet_link": False,
        },
        _student(),
    )
    assert prop["booking_id"]
    bid = prop["booking_id"]

    # Confirm via execute_phase4_mcp_tool: blocked when confirm=False, succeeds when confirm=True
    blocked_c = calendar_mcp_client.execute_phase4_mcp_tool(
        "confirm_appointment", {"booking_id": bid}, _faculty(), confirm=False
    )
    assert blocked_c["status"] == "confirmation_required"

    conf_res = calendar_mcp_client.execute_phase4_mcp_tool(
        "confirm_appointment", {"booking_id": bid}, _faculty(), confirm=True
    )
    assert conf_res["status"] == "confirmed"

    # Status, reschedule, cancel via MCP
    stat = calendar_mcp_client.execute_phase4_mcp_tool(
        "get_booking_status", {"booking_id": bid}, _student()
    )
    assert stat["booking"]["status"].lower() == "confirmed"

    resched = calendar_mcp_client.execute_phase4_mcp_tool(
        "reschedule_appointment",
        {
            "booking_id": bid,
            "new_start_at": f"{FUTURE_WED.isoformat()}T15:00:00+05:30",
            "new_end_at": f"{FUTURE_WED.isoformat()}T15:30:00+05:30",
            "reason": "Lab extended",
        },
        _student(),
        confirm=True,
    )
    assert resched["status"] in ("rescheduled", "confirmed")

    canc = calendar_mcp_client.execute_phase4_mcp_tool(
        "cancel_appointment", {"booking_id": bid, "reason": "Resolved"}, _student(), confirm=True
    )
    assert canc["status"] == "cancelled"

    # Common slots + create_group_meeting + get_shared_events
    common = calendar_mcp_client.execute_phase4_mcp_tool(
        "find_common_meeting_slots",
        {
            "participant_queries": ["202401001", "STU_ANANYA"],
            "start_at": f"{FUTURE_WED.isoformat()}T09:00:00+05:30",
            "end_at": f"{FUTURE_WED.isoformat()}T18:00:00+05:30",
            "duration_minutes": 30,
        },
        _student(),
    )
    assert common["status"] == "ok" and len(common["candidates"]) >= 1

    grp = calendar_mcp_client.execute_phase4_mcp_tool(
        "create_group_meeting",
        {
            "title": "Project Sync",
            "start_at": f"{FUTURE_WED.isoformat()}T16:00:00+05:30",
            "end_at": f"{FUTURE_WED.isoformat()}T16:30:00+05:30",
            "participants": ["STU_ANANYA"],
            "create_meet_link": False,
        },
        _student(),
        confirm=True,
    )
    assert grp["status"] == "confirmed"

    shared = calendar_mcp_client.execute_phase4_mcp_tool("get_shared_events", {}, _student())
    assert shared["status"] == "ok" and isinstance(shared["events"], list)


def test_phase4_mcp_timeout_and_exception_paths(isolated_env, monkeypatch):
    monkeypatch.setattr(calendar_mcp_client, "_call_mcp_tool", Mock(side_effect=TimeoutError("timed out")))
    res_to = calendar_mcp_client.execute_phase4_mcp_tool(
        "get_shared_events", {}, _student()
    )
    assert res_to["error"] == "timeout"

    monkeypatch.setattr(calendar_mcp_client, "_call_mcp_tool", Mock(side_effect=RuntimeError("boom")))
    res_err = calendar_mcp_client.execute_phase4_mcp_tool(
        "get_shared_events", {}, _student()
    )
    assert res_err["error"] == "mcp_error"


# ── §9G: Conversational Multi-Turn Booking, Group Privacy & Graph Routing ────


def test_conversational_multiturn_faculty_booking_flow(isolated_env, monkeypatch):
    _seed_directory(monkeypatch)
    monkeypatch.setattr(planner_orchestrator, "_now_ist", lambda: FIXED_NOW)
    monkeypatch.setattr(intent_extractor, "extract_calendar_intent", lambda q, **kw: intent_extractor._deterministic_fallback_intent(q, now_ist=kw["now_ist"], active_task=kw.get("active_task"), source="deterministic"))

    agent = TimetableAgent()
    thread_id = "conv-p4-1"
    stu = _student()
    statuses: list[dict] = []

    # Turn 1: initial vague faculty booking request -> lists alternatives (no booking mutated yet)
    r1 = agent.run(
        query="Arrange a meeting with Prof. Mehta next week",
        identity=stu,
        thread_id=thread_id,
        status_callback=statuses.append,
    )
    assert r1["used_tools"] is True
    assert r1["action_required"]["clarification"] is not None
    assert len(r1["action_required"]["alternatives"]) >= 2
    assert r1["action_required"]["faculty_name"] == "Prof. Rajesh Mehta"
    assert booking_service.list_bookings_for_user(stu) == []

    # Turn 2: narrow by day and period ("Wednesday afternoon") preserving faculty draft
    assert _should_route_to_phase2("Wednesday afternoon", stu, thread_id=thread_id) is True
    r2 = agent.run(
        query="Wednesday afternoon",
        identity=stu,
        thread_id=thread_id,
        status_callback=statuses.append,
    )
    alts2 = r2["action_required"]["alternatives"]
    assert len(alts2) >= 1
    assert all(a["date"] == FUTURE_WED.isoformat() for a in alts2)
    assert all(12 <= int(a["start_time"][:2]) < 17 for a in alts2)
    assert r2["action_required"]["faculty_name"] == "Prof. Rajesh Mehta"

    # Turn 3: select concrete time ("2 PM") -> produces confirmation preview card
    r3 = agent.run(
        query="2 PM",
        identity=stu,
        thread_id=thread_id,
        status_callback=statuses.append,
    )
    card3 = r3["action_required"]
    assert card3["phase"] == "waiting_for_confirmation"
    assert card3["plan_hash"]
    assert card3["faculty_name"] == "Prof. Rajesh Mehta"
    assert len(card3["plan_items"]) == 1
    assert card3["plan_items"][0]["start_time"] == "14:00"

    # Turn 4: reject mismatched planHash -> blocked safely without writing
    bad_hash = agent.run(
        query="Confirm",
        identity=stu,
        thread_id=thread_id,
        calendar_action={
            "taskId": card3["task_id"],
            "planRevision": card3["plan_revision"],
            "planHash": "tampered-hash",
            "decision": "confirm",
        },
    )
    assert "updated" in bad_hash["answer"].lower() or "mismatch" in bad_hash["answer"].lower()
    assert booking_service.list_bookings_for_user(stu) == []

    # Turn 4b: real "confirm" executes + verifies via booking_record_check
    r4 = agent.run(
        query="confirm",
        identity=stu,
        thread_id=thread_id,
        status_callback=statuses.append,
    )
    assert r4["action_required"]["phase"] == "completed"
    bid = r4["action_required"].get("booking_id")
    assert bid
    saved_booking = booking_service.get_booking_detail(stu, bid)
    assert saved_booking.status.value.lower() in ("confirmed", "pending_confirmation")
    assert any(s.get("phase") in ("booking_confirmed", "booking_proposed") for s in statuses)


def test_conversational_group_slots_privacy_and_slot_pick(isolated_env, monkeypatch):
    _seed_directory(monkeypatch)
    monkeypatch.setattr(planner_orchestrator, "_now_ist", lambda: FIXED_NOW)
    monkeypatch.setattr(intent_extractor, "extract_calendar_intent", lambda q, **kw: intent_extractor._deterministic_fallback_intent(q, now_ist=kw["now_ist"], active_task=kw.get("active_task"), source="deterministic"))

    # Inject a private calendar event with sensitive title on Ananya's Google Calendar
    from pipeline.google_calendar import reader as gcal_reader
    token_vault.store_tokens("STU_ANANYA", "tok", "ref", "2099-01-01T00:00:00Z", token_vault.SCOPE_READONLY)
    from pipeline.google_calendar import client as gcal_client

    # Exercise the fallback without contacting Google.
    def fail_free_busy(*args, **kwargs):
        raise TimeoutError("fixture free/busy timeout")

    def list_events(erp_id, start, end, **kwargs):
        events = []
        if erp_id == "STU_ANANYA":
            events.append({
                "id": "priv1", "summary": "PRIVATE_THERAPY_SESSION",
                "start": f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
                "end": f"{FUTURE_WED.isoformat()}T15:00:00+05:30",
                "transparency": "opaque",
            })
        return {"status": "ok", "events": events, "calendars_checked": ["primary"]}

    monkeypatch.setattr(gcal_client, "query_free_busy", fail_free_busy)
    monkeypatch.setattr(gcal_reader, "list_events_in_range", list_events)

    agent = TimetableAgent()
    stu = _student()
    thread_id = "conv-grp-1"

    res1 = agent.run(
        query=f"Find common free slots with Ananya Patel and Prof. Rajesh Mehta on {FUTURE_WED.isoformat()}",
        identity=stu,
        thread_id=thread_id,
    )
    assert "PRIVATE_THERAPY_SESSION" not in str(res1)
    assert res1["action_required"]["availability_summary"]["privacy_note"]
    assert len(res1["action_required"]["alternatives"]) >= 1

    # Pick slot 0 via card action -> converts to Phase 4 confirmation card
    card1 = res1["action_required"]
    picked = agent.run(
        query="Pick option 1",
        identity=stu,
        thread_id=thread_id,
        calendar_action={
            "taskId": card1["task_id"],
            "planRevision": card1["plan_revision"],
            "decision": "alternatives",
            "slotIndex": 0,
        },
    )
    assert picked["action_required"]["phase"] == "waiting_for_confirmation"
    assert picked["action_required"]["participants"]


def test_conversational_faculty_role_and_graph_no_rag_fallthrough(isolated_env, monkeypatch):
    _seed_directory(monkeypatch)
    monkeypatch.setattr(planner_orchestrator, "_now_ist", lambda: FIXED_NOW)
    monkeypatch.setattr(intent_extractor, "extract_calendar_intent", lambda q, **kw: intent_extractor._deterministic_fallback_intent(q, now_ist=kw["now_ist"], active_task=kw.get("active_task"), source="deterministic"))

    agent = TimetableAgent()
    fac = _faculty()

    # Faculty can query availability rules & shared events & book meetings, while study-plan mutations stay blocked
    rules_res = agent.run(query="Show my availability rules", identity=fac, thread_id="fac-t1")
    assert "availability rules" in rules_res["answer"].lower()

    study_blocked = agent.run(query="Create a study plan for tomorrow", identity=fac, thread_id="fac-t2")
    assert "read-only" in study_blocked["answer"].lower()

    # AuraChatGraph._personal_tools_single allows faculty Phase 4 turns and never falls through AURA-GRAPH-004 on failure
    from pipeline.aura_chat_graph import AuraChatGraph
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.timetable_agent = Mock()
    graph.timetable_agent.run = Mock(side_effect=RuntimeError("db temporary down"))
    out_state = graph._personal_tools_single({
        "query": "Arrange a meeting with Prof. Rajesh Mehta tomorrow",
        "history": [],
        "identity": SimpleNamespace(**fac),
        "thread_id": "g-t1",
    })
    assert out_state.get("result") is not None
    assert "couldn't complete" in out_state["result"]["answer"].lower()


def test_conversational_manage_appointment_reschedule_cancel_and_shared_events(isolated_env, monkeypatch):
    _seed_directory(monkeypatch)
    monkeypatch.setattr(planner_orchestrator, "_now_ist", lambda: FIXED_NOW)
    monkeypatch.setattr(intent_extractor, "extract_calendar_intent", lambda q, **kw: intent_extractor._deterministic_fallback_intent(q, now_ist=kw["now_ist"], active_task=kw.get("active_task"), source="deterministic"))

    stu = _student()
    fac = _faculty()
    appt = booking_service.propose_booking(
        stu,
        booking_type="faculty_appointment",
        title="Midterm Review",
        start_at_iso=f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
        end_at_iso=f"{FUTURE_WED.isoformat()}T14:30:00+05:30",
        host_query="FAC_MEHTA",
        create_meet_link=False,
    )

    agent = TimetableAgent()
    status_res = agent.run(query=f"Status of booking {appt.booking_id}", identity=stu, thread_id="mgr-1")
    assert appt.booking_id in status_res["answer"]

    # Direct reschedule via calendarAction (omits endAt -> auto-computed from booking duration; type == 'booking' & lowercase status)
    resched_act = agent.run(
        query="Reschedule appointment",
        identity=stu,
        calendar_action={
            "bookingId": appt.booking_id,
            "bookingRevision": appt.revision,
            "decision": "reschedule",
            "startAt": f"{FUTURE_WED.isoformat()}T15:00:00+05:30",
            "reason": "Conflict",
        },
    )
    assert "rescheduled" in resched_act["answer"].lower()
    assert resched_act["action_required"]["type"] == "booking"
    assert resched_act["action_required"]["status"] in ("pending_confirmation", "rescheduled", "confirmed")

    # Cancel appointment in chat -> confirm
    canc_turn = agent.run(query=f"Cancel booking {appt.booking_id}", identity=stu, thread_id="mgr-canc")
    assert canc_turn["action_required"]["phase"] == "waiting_for_confirmation"
    canc_done = agent.run(query="confirm", identity=stu, thread_id="mgr-canc")
    assert canc_done["action_required"]["phase"] == "completed"
    assert booking_service.get_booking_detail(stu, appt.booking_id).status.value.lower() == "cancelled"

    # Shared events: student denied creating; faculty creates & confirms; student RSVPs
    stu_ev_deny = agent.run(query="Announce seminar AI Talk tomorrow at 11 AM", identity=stu, thread_id="se-stu")
    assert "only faculty" in stu_ev_deny["answer"].lower()

    fac_ev = agent.run(query=f"Announce seminar AI Talk on {FUTURE_WED.isoformat()} at 11:00 AM", identity=fac, thread_id="se-fac")
    assert fac_ev["action_required"]["phase"] == "waiting_for_confirmation"
    fac_ev_done = agent.run(query="confirm", identity=fac, thread_id="se-fac")
    assert fac_ev_done["action_required"]["phase"] == "completed"

    ev_list = agent.run(query="Show upcoming shared campus events", identity=stu, thread_id="se-list")
    assert "AI Talk" in ev_list["answer"]


# ── §9F & §9H: Atomic Task Claim, RUNNING Receipt Guard, Verifier & Monitor ──


def test_task_claim_atomicity_running_receipt_rejection_and_monitor_retries(isolated_env, monkeypatch):
    _seed_directory(monkeypatch)
    stu = _student()
    act = PlannedAction(
        action_id="a_prop",
        action_type=ActionType.PROPOSE_APPOINTMENT,
        tool_name="propose_appointment",
        description="Book Prof. Mehta",
        input_params={
            "booking_type": "faculty_appointment",
            "title": "Atomicity Check",
            "start_at": f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
            "end_at": f"{FUTURE_WED.isoformat()}T14:30:00+05:30",
            "host_erp_id": "FAC_MEHTA",
            "create_meet_link": False,
        },
        expected_result="Booking created",
        changes_external_state=True,
        requires_confirmation=True,
        verification_method="booking_record_check",
    )
    plan = plan_builder._finalize_plan(
        ActionPlan(
            task_id="t_atomic_1",
            erp_id="202401001",
            user_role="student",
            intent=CalendarIntentType.BOOK_APPOINTMENT,
            objective="Atomicity Check",
            date_range_start=f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
            date_range_end=f"{FUTURE_WED.isoformat()}T14:30:00+05:30",
            planned_actions=[act],
            confirmation_required=True,
            status=PlanStatus.WAITING_FOR_CONFIRMATION,
        )
    )
    task = task_store.create_task(plan, thread_id="atomic-thread")
    task = task_store.confirm_task_revision(
        task.task_id, "202401001", expected_revision=1, expected_plan_hash=plan.plan_hash
    )

    # First claim transitions READY -> RUNNING
    claimed = task_store.claim_task_execution(
        task.task_id, "202401001", expected_revision=1, expected_plan_hash=plan.plan_hash
    )
    assert claimed.status == PlanStatus.RUNNING

    # Second concurrent claim must fail cleanly!
    with pytest.raises(TaskStateError, match="running"):
        task_store.claim_task_execution(task.task_id, "202401001")
    with pytest.raises(TaskStateError, match="RUNNING"):
        plan_executor.execute_plan(task.task_id, stu, strict_staleness=False)

    # Reset task back to READY to test RUNNING action receipt rejection inside execute_plan
    task_store.save_execution_state(
        task.task_id,
        "202401001",
        status=PlanStatus.READY,
        current_plan=plan.model_copy(update={"status": PlanStatus.READY}),
        execution_results=[],
        event_refs=[],
    )
    idem_key = f"202401001:{task.task_id}:1:a_prop"
    claimed_rec, _ = task_store.claim_action_receipt(
        idem_key, task_id=task.task_id, erp_id="202401001", action_id="a_prop", action_type=ActionType.PROPOSE_APPOINTMENT.value
    )
    assert claimed_rec is True
    res_running = plan_executor.execute_plan(task.task_id, stu, strict_staleness=False)
    assert res_running.overall_status == PlanStatus.FAILED
    assert "concurrently" in res_running.action_outcomes[0].error.lower()

    # Verifier booking_record_check handles missing booking_id and mismatches cleanly
    missing_ver = plan_verifier.verify_action_outcome(
        act,
        ActionExecutionOutcome(action_id="a1", action_type=ActionType.PROPOSE_APPOINTMENT, status=PlanStatus.COMPLETED, idempotency_key="k", result={}),
        stu,
    )
    assert missing_ver.status == "unverified"

    # Goal monitor runs notification_coordinator.process_due_notification_retries() on tick
    called_retries = {"n": 0}
    monkeypatch.setattr(
        notification_coordinator,
        "process_due_notification_retries",
        lambda **kw: (called_retries.__setitem__("n", called_retries["n"] + 1) or {"processed": 0}),
    )
    monkeypatch.setattr(goal_monitor, "redis_client", None)
    tick_summary = goal_monitor.run_monitoring_tick(now=datetime.now(timezone.utc))
    assert called_retries["n"] == 1
    assert "notification_retries" in tick_summary


def test_phase4_executor_all_actions_and_verifier_branches(isolated_env, monkeypatch):
    """Exercise all remaining Phase 4 plan_executor actions & booking/shared-event verifiers."""
    _seed_directory(monkeypatch)
    stu = _student()
    fac = _faculty()
    s_iso = f"{FUTURE_WED.isoformat()}T14:00:00+05:30"
    e_iso = f"{FUTURE_WED.isoformat()}T14:30:00+05:30"
    s2_iso = f"{FUTURE_WED.isoformat()}T15:00:00+05:30"
    e2_iso = f"{FUTURE_WED.isoformat()}T15:30:00+05:30"

    def _run_action(act: PlannedAction, ident: dict, intent: CalendarIntentType, *, confirm: bool = True):
        pl = plan_builder._finalize_plan(
            ActionPlan(
                task_id=f"t_{act.action_id}",
                erp_id=ident["erp_id"],
                user_role=ident["role"],
                intent=intent,
                objective=act.description,
                date_range_start=s_iso,
                date_range_end=e2_iso,
                planned_actions=[act],
                confirmation_required=confirm,
                status=PlanStatus.WAITING_FOR_CONFIRMATION if confirm else PlanStatus.READY,
            )
        )
        t = task_store.create_task(pl, thread_id=f"th_{act.action_id}")
        if confirm:
            t = task_store.confirm_task_revision(t.task_id, ident["erp_id"], expected_revision=1, expected_plan_hash=pl.plan_hash)
        return plan_executor.execute_plan(t.task_id, ident, strict_staleness=False)

    # Read-only Phase 4 actions via executor
    r_fa = _run_action(
        PlannedAction(
            action_id="ro_fa",
            action_type=ActionType.GET_FACULTY_AVAILABILITY,
            tool_name="get_faculty_availability",
            description="Fac avail",
            input_params={"faculty_erp_id": "FAC_MEHTA", "date": FUTURE_WED.isoformat()},
            expected_result="ok",
        ),
        stu,
        CalendarIntentType.FIND_FACULTY_AVAILABILITY,
        confirm=False,
    )
    assert r_fa.overall_status == PlanStatus.COMPLETED

    r_fc = _run_action(
        PlannedAction(
            action_id="ro_fc",
            action_type=ActionType.FIND_COMMON_SLOTS,
            tool_name="find_common_meeting_slots",
            description="Common slots",
            input_params={"participant_erp_ids": ["202401001", "STU_ANANYA"], "date": FUTURE_WED.isoformat()},
            expected_result="ok",
        ),
        stu,
        CalendarIntentType.FIND_COMMON_SLOTS,
        confirm=False,
    )
    assert r_fc.overall_status == PlanStatus.COMPLETED

    # Propose (proposal_only=True) -> Confirm -> Reschedule -> Verify mismatch -> Status -> Cancel
    r_prop = _run_action(
        PlannedAction(
            action_id="w_prop",
            action_type=ActionType.PROPOSE_APPOINTMENT,
            tool_name="propose_appointment",
            description="Propose",
            input_params={"title": "Exec Flow", "start_at": s_iso, "end_at": e_iso, "host_erp_id": "FAC_MEHTA", "proposal_only": True, "create_meet_link": False},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="booking_record_check",
        ),
        stu,
        CalendarIntentType.BOOK_APPOINTMENT,
    )
    assert r_prop.overall_status == PlanStatus.COMPLETED
    bid = r_prop.action_outcomes[0].result["booking_id"]

    r_conf = _run_action(
        PlannedAction(
            action_id="w_conf",
            action_type=ActionType.CONFIRM_APPOINTMENT,
            tool_name="confirm_appointment",
            description="Confirm",
            input_params={"booking_id": bid, "create_meet_link": False},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="booking_record_check",
        ),
        fac,
        CalendarIntentType.MANAGE_APPOINTMENT,
    )
    assert r_conf.overall_status == PlanStatus.COMPLETED

    r_stat = _run_action(
        PlannedAction(
            action_id="ro_stat",
            action_type=ActionType.GET_BOOKING_STATUS,
            tool_name="get_booking_status",
            description="Status",
            input_params={"booking_id": bid},
            expected_result="ok",
        ),
        stu,
        CalendarIntentType.MANAGE_APPOINTMENT,
        confirm=False,
    )
    assert r_stat.overall_status == PlanStatus.COMPLETED

    r_resch = _run_action(
        PlannedAction(
            action_id="w_resch",
            action_type=ActionType.RESCHEDULE_APPOINTMENT,
            tool_name="reschedule_appointment",
            description="Reschedule",
            input_params={"booking_id": bid, "start_at": s2_iso, "end_at": e2_iso, "reason": "Move"},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="booking_record_check",
        ),
        stu,
        CalendarIntentType.MANAGE_APPOINTMENT,
    )
    assert r_resch.overall_status == PlanStatus.COMPLETED

    # Verifier mismatch checks (rescheduled wrong start time + cancel on active booking)
    bad_ver = plan_verifier.verify_action_outcome(
        PlannedAction(
            action_id="v1",
            action_type=ActionType.RESCHEDULE_APPOINTMENT,
            tool_name="reschedule_appointment",
            description="v1",
            input_params={"booking_id": bid, "start_at": s_iso},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="booking_record_check",
        ),
        ActionExecutionOutcome(action_id="v1", action_type=ActionType.RESCHEDULE_APPOINTMENT, status=PlanStatus.COMPLETED, idempotency_key="k1", result={"booking_id": bid}),
        stu,
    )
    assert bad_ver.status == "mismatch"

    r_canc = _run_action(
        PlannedAction(
            action_id="w_canc",
            action_type=ActionType.CANCEL_APPOINTMENT,
            tool_name="cancel_appointment",
            description="Cancel",
            input_params={"booking_id": bid, "reason": "Done"},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="booking_record_check",
        ),
        stu,
        CalendarIntentType.MANAGE_APPOINTMENT,
    )
    assert r_canc.overall_status == PlanStatus.COMPLETED

    # Group meeting + Shared event create / list / RSVP + Set faculty rules
    r_grp = _run_action(
        PlannedAction(
            action_id="w_grp",
            action_type=ActionType.CREATE_GROUP_MEETING,
            tool_name="create_group_meeting",
            description="Group",
            input_params={"title": "Exec Group", "start_at": s_iso, "end_at": e_iso, "participant_erp_ids": ["STU_ANANYA"], "create_meet_link": False},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="booking_record_check",
        ),
        stu,
        CalendarIntentType.SCHEDULE_GROUP_MEETING,
    )
    assert r_grp.overall_status == PlanStatus.COMPLETED

    r_se = _run_action(
        PlannedAction(
            action_id="w_se",
            action_type=ActionType.CREATE_SHARED_EVENT,
            tool_name="create_shared_event",
            description="Shared",
            input_params={"title": "Dept Seminar", "start_at": f"{FUTURE_WED.isoformat()}T10:00:00+05:30", "end_at": f"{FUTURE_WED.isoformat()}T11:00:00+05:30"},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="shared_event_check",
        ),
        fac,
        CalendarIntentType.CREATE_SHARED_EVENT,
    )
    assert r_se.overall_status == PlanStatus.COMPLETED
    se_id = r_se.action_outcomes[0].result["event_id"]

    r_rsvp = _run_action(
        PlannedAction(
            action_id="w_rsvp",
            action_type=ActionType.RSVP_SHARED_EVENT,
            tool_name="rsvp_shared_event",
            description="RSVP",
            input_params={"event_id": se_id, "rsvp_status": "going"},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="shared_event_check",
        ),
        stu,
        CalendarIntentType.LIST_SHARED_EVENTS,
    )
    assert r_rsvp.overall_status == PlanStatus.COMPLETED

    r_se_list = _run_action(
        PlannedAction(
            action_id="ro_se",
            action_type=ActionType.GET_SHARED_EVENTS,
            tool_name="get_shared_events",
            description="List",
            input_params={},
            expected_result="ok",
        ),
        stu,
        CalendarIntentType.LIST_SHARED_EVENTS,
        confirm=False,
    )
    assert r_se_list.overall_status == PlanStatus.COMPLETED

    r_rules = _run_action(
        PlannedAction(
            action_id="w_rules",
            action_type=ActionType.SET_AVAILABILITY_RULES,
            tool_name="set_availability_rules",
            description="Rules",
            input_params={"rules": [{"rule_kind": "recurring_office_hours", "day_of_week": 2, "start_time": "14:00", "end_time": "16:00", "is_active": True}]},
            expected_result="ok",
            changes_external_state=True,
            requires_confirmation=True,
        ),
        fac,
        CalendarIntentType.MANAGE_FACULTY_AVAILABILITY,
    )
    assert r_rules.overall_status == PlanStatus.COMPLETED


def test_phase4_mcp_and_chat_edge_branches(isolated_env, monkeypatch):
    """Cover ambiguity, missing faculty, conversational reschedule, group direct book, and MCP error mapping."""
    _seed_directory(monkeypatch)
    monkeypatch.setattr(planner_orchestrator, "_now_ist", lambda: FIXED_NOW)
    monkeypatch.setattr(intent_extractor, "extract_calendar_intent", lambda q, **kw: intent_extractor._deterministic_fallback_intent(q, now_ist=kw["now_ist"], active_task=kw.get("active_task"), source="deterministic"))

    agent = TimetableAgent()
    stu = _student()
    fac = _faculty()

    # Missing faculty + ambiguous faculty ("Prof.") + not found faculty
    r_miss = agent.run(query="Book an appointment tomorrow", identity=stu, thread_id="e1")
    assert "which faculty" in r_miss["answer"].lower()
    r_amb = agent.run(query="Arrange a meeting with Prof. X next week", identity=stu, thread_id="e2")
    assert "no faculty" in r_amb["answer"].lower() or "multiple" in r_amb["answer"].lower()

    # Force multiple faculty matches on query "Prof."
    monkeypatch.setattr(
        directory_service,
        "resolve_faculty",
        lambda _q, **_k: [
            DirectoryParticipant(erp_id="F1", role="faculty", display_name="Prof. Alpha", department="ICT"),
            DirectoryParticipant(erp_id="F2", role="faculty", display_name="Prof. Beta", department="ICT"),
        ],
    )
    r_multi = agent.run(query="Book an appointment with Prof. Beta", identity=stu, thread_id="e3")
    assert "multiple faculty" in r_multi["answer"].lower()

    # Direct time match on BOOK_APPOINTMENT & SCHEDULE_GROUP_MEETING & conversational RESCHEDULE
    _seed_directory(monkeypatch)
    r_dir = agent.run(
        query=f"Book an appointment with Prof. Mehta on {FUTURE_WED.isoformat()} at 2:00 PM",
        identity=stu,
        thread_id="e4",
    )
    assert r_dir["action_required"]["phase"] == "waiting_for_confirmation"

    r_grp_dir = agent.run(
        query=f"Schedule a group meeting with Ananya Patel and Prof. Mehta on {FUTURE_WED.isoformat()} at 4:00 PM",
        identity=stu,
        thread_id="e5",
    )
    assert r_grp_dir["action_required"]["phase"] == "waiting_for_confirmation"

    # Reschedule in chat via booking ID
    appt = booking_service.propose_booking(
        stu,
        booking_type="faculty_appointment",
        title="Resched Chat",
        start_at_iso=f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
        end_at_iso=f"{FUTURE_WED.isoformat()}T14:30:00+05:30",
        host_query="FAC_MEHTA",
        create_meet_link=False,
    )
    r_resch = agent.run(
        query=f"Reschedule booking {appt.booking_id} to {FUTURE_WED.isoformat()} at 3:00 PM",
        identity=stu,
        thread_id="e6",
    )
    assert r_resch["action_required"]["phase"] == "waiting_for_confirmation"

    # When is faculty free + RSVP via chat
    r_fac_free = agent.run(query=f"When is Prof. Mehta free on {FUTURE_WED.isoformat()}", identity=stu, thread_id="e7")
    assert "available slots" in r_fac_free["answer"].lower()

    se = shared_events_service.create_shared_event(
        fac,
        title="Talk",
        start_at_iso=f"{FUTURE_WED.isoformat()}T10:00:00+05:30",
        end_at_iso=f"{FUTURE_WED.isoformat()}T11:00:00+05:30",
    )
    r_rsvp_chat = agent.run(query=f"RSVP going to shared event {se.event_id}", identity=stu, thread_id="e8")
    assert "recorded your rsvp" in r_rsvp_chat["answer"].lower()

    # MCP direct error mappings
    assert gcal_server.confirm_appointment("FAC_MEHTA", "bkg_missing", confirm=True)["error"] == "not_found"
    assert gcal_server.cancel_appointment("STU_ANANYA", appt.booking_id, confirm=True)["status"] == "forbidden"
    assert gcal_server.find_common_meeting_slots("202401001", ["202401001"], "bad", "bad")["error"] == "invalid_range"

    # LLM payload coercion preserves noisy aliases (e.g. 'propose' -> 'new', 'approve'/'reject' supported)
    coerced_prop = intent_extractor._coerce_llm_intent_payload({"intent": "BOOK_APPOINTMENT", "followup_action": "propose"})
    validated_prop = intent_extractor.ExtractedIntent.model_validate({**coerced_prop, "source": "llm"})
    assert validated_prop.followup_action == "new"
    assert intent_extractor.ExtractedIntent(intent=CalendarIntentType.MANAGE_GOAL, followup_action="approve").followup_action == "approve"
