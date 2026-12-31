"""Consolidated Google Calendar MCP server/client, prompt wiring, connect flow, and Phase 4 MCP chat tests."""


from __future__ import annotations

import asyncio
from mcp_servers import gcal_server
from pipeline.google_calendar import timetable_sync
from pipeline.timetable import calendar_mcp_client as cmc
from pathlib import Path
from pipeline.prompt_loader import load_calendar_mcp_system_prompt
import types
from pipeline.timetable.agent import (
    TimetableAgent,
    TIMETABLE_TOOL_REGISTRY,
    calendar_mcp_registry,
    _required_calendar_tool,
    _is_calendar_unsync_intent,
    _is_timetable_edit_intent,
)
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from zoneinfo import ZoneInfo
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




# ── test_gcal_mcp_server ──

def _tool_names() -> set[str]:
    tools = asyncio.run(gcal_server.mcp.list_tools())
    return {t.name for t in tools}

class TestGcalMcpServer:
    def test_all_four_calendar_tools_registered(self):
        assert {
            "calendar_status",
            "preview_timetable_sync",
            "sync_timetable_to_calendar",
            "unsync_timetable_from_calendar",
        } <= _tool_names()

    def test_sync_delegates_to_timetable_sync_apply_with_identity(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(
            timetable_sync, "apply",
            lambda identity, **kwargs: (
                seen.update({"identity": identity, **kwargs})
                or {"status": "synced", "created": 5}
            ),
        )
        result = gcal_server.sync_timetable_to_calendar("S1")
        assert result == {"status": "synced", "created": 5}
        assert seen == {
            "identity": {"role": "student", "erp_id": "S1"},
            "async_mode": False,
        }

    def test_preview_does_not_call_apply(self, monkeypatch):
        calls = []
        monkeypatch.setattr(timetable_sync, "preview", lambda identity: calls.append(("preview", identity)) or {"status": "confirmation_required"})
        monkeypatch.setattr(timetable_sync, "apply", lambda identity: calls.append(("apply", identity)) or {"status": "synced"})

        result = gcal_server.preview_timetable_sync("S1")

        assert result["status"] == "confirmation_required"
        assert calls == [("preview", {"role": "student", "erp_id": "S1"})]

    def test_status_and_unsync_delegate(self, monkeypatch):
        monkeypatch.setattr(timetable_sync, "status", lambda identity: {"calendar_linked": True, "_id": identity["erp_id"]})
        monkeypatch.setattr(timetable_sync, "unsync", lambda identity: {"status": "unsynced", "removed": 3, "_id": identity["erp_id"]})

        assert gcal_server.calendar_status("S9") == {"calendar_linked": True, "_id": "S9"}
        assert gcal_server.unsync_timetable_from_calendar("S9") == {"status": "unsynced", "removed": 3, "_id": "S9"}


# ── test_calendar_mcp_client ──

_CAL_TOOLS = {
    "calendar_status",
    "preview_timetable_sync",
    "sync_timetable_to_calendar",
    "unsync_timetable_from_calendar",
}

class TestCalendarMcpClient:
    def test_all_four_tools_exposed_student_only(self):
        assert {t.name for t in cmc.calendar_mcp_tools_for_role("student")} == _CAL_TOOLS
        assert cmc.calendar_mcp_tools_for_role("faculty") == []

    def test_erp_id_never_in_model_facing_schema(self):
        for t in cmc.calendar_mcp_tools():
            assert "erp_id" not in t.parameters.get("properties", {})
            assert "erp_id" not in t.parameters.get("required", [])

    def test_sync_handler_injects_identity_erp_id(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(
            timetable_sync, "apply",
            lambda identity, **kwargs: (
                seen.update({"identity": identity, **kwargs})
                or {"status": "synced", "created": 5}
            ),
        )
        result = cmc.calendar_mcp_registry()["sync_timetable_to_calendar"].handler(
            {"role": "student", "erp_id": "S1"}
        )
        assert result == {"status": "synced", "created": 5}
        assert seen == {
            "identity": {"role": "student", "erp_id": "S1"},
            "async_mode": False,
        }

    def test_handler_ignores_model_supplied_erp_id(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(
            timetable_sync, "apply",
            lambda identity, **kwargs: (
                seen.update({"identity": identity, **kwargs}) or {"status": "synced"}
            ),
        )
        cmc.calendar_mcp_registry()["sync_timetable_to_calendar"].handler(
            {"role": "student", "erp_id": "REAL"}, erp_id="ATTACKER"
        )
        assert seen["identity"]["erp_id"] == "REAL"

    def test_preview_does_not_apply(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            timetable_sync, "preview",
            lambda identity: calls.append("preview") or {"status": "confirmation_required"},
        )
        monkeypatch.setattr(
            timetable_sync, "apply",
            lambda identity: calls.append("apply") or {"status": "synced"},
        )
        result = cmc.calendar_mcp_registry()["preview_timetable_sync"].handler(
            {"role": "student", "erp_id": "S1"}, request_context=None
        )
        assert result["status"] == "confirmation_required"
        assert calls == ["preview"]


# ── test_calendar_mcp_prompt_wiring ──

RAG_DIR = Path(__file__).resolve().parents[2]
PROMPT_PATH = RAG_DIR / "p&q" / "calendar_mcp_system_prompt.md"

AGENT_PATH = RAG_DIR / "pipeline" / "timetable" / "agent.py"

MCP_SERVER_PATH = RAG_DIR / "mcp_servers" / "gcal_server.py"

class TestCalendarMcpPromptWiring:
    def test_calendar_mcp_prompt_is_loaded_by_the_timetable_agent(self):
        prompt = PROMPT_PATH.read_text(encoding="utf-8")
        agent = AGENT_PATH.read_text(encoding="utf-8")
        mcp_server = MCP_SERVER_PATH.read_text(encoding="utf-8")

        assert load_calendar_mcp_system_prompt() == prompt.strip()
        assert "preview_timetable_sync" in prompt
        assert "sync_timetable_to_calendar" in prompt
        assert "CALENDAR_MCP_SYSTEM_PROMPT" in agent
        assert "load_calendar_mcp_system_prompt" in agent
        assert "instructions=load_calendar_mcp_system_prompt()" in mcp_server

    def test_calendar_mcp_prompt_overrides_generic_personal_data_refusals(self):
        prompt = load_calendar_mcp_system_prompt()
        normalized_prompt = " ".join(prompt.split())

        assert "take precedence over generic rules about personal data" in normalized_prompt
        assert '"sync my Google Calendar"' in normalized_prompt
        assert "call `sync_timetable_to_calendar` immediately" in normalized_prompt
        assert "do not ask for section, electives, or another confirmation" in normalized_prompt
        assert "Google Calendar only, not Google Classroom" in normalized_prompt
        assert "Never answer a supported request with a generic refusal" in normalized_prompt
        assert "sync my google calendar with my time table" in normalized_prompt
        assert "add my timetable to google calendar" in normalized_prompt
        assert "do it for me" in normalized_prompt
        assert "connect to my google calendar" in normalized_prompt
        assert "syncs their timetable automatically" in normalized_prompt
        assert "crisis counseling" in normalized_prompt
        assert "the personal-records reply" in normalized_prompt
        assert "ERP" not in prompt


# ── test_calendar_connect_prompt ──

class _FakeToolCall:
    def __init__(self, name, arguments="{}", call_id="call_1"):
        self.id = call_id
        self.type = "function"
        self.function = types.SimpleNamespace(name=name, arguments=arguments)

    def model_dump(self, exclude_none=False):
        # The real SDK object serialises itself; the agent replays tool calls from this.
        return {
            "id": self.id,
            "type": self.type,
            "function": {"name": self.function.name, "arguments": self.function.arguments},
        }

def _response(message):
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

def _msg(content=None, tool_calls=None):
    return types.SimpleNamespace(content=content, tool_calls=tool_calls)

def _orch_with_llm(monkeypatch, first_message, follow_up="Here's what I did."):
    orch = TimetableAgent()
    calls = {"n": 0}

    def fake_call_llm(messages, tools=None, tool_choice=None):
        calls["n"] += 1
        return _response(first_message if calls["n"] == 1 else _msg(content=follow_up))

    monkeypatch.setattr(orch, "_call_llm", fake_call_llm)
    return orch

def _no_llm_orch(monkeypatch):
    """An orchestrator whose LLM call fails loudly. The deterministic calendar
    path runs the decided tool itself, so a supported calendar request must
    never reach the model -- that is exactly what keeps it working when a
    self-hosted model won't emit a forced tool call."""
    orch = TimetableAgent()

    def _boom(*_a, **_k):
        raise AssertionError("deterministic calendar path must not call the LLM")

    monkeypatch.setattr(orch, "_call_llm", _boom)
    return orch

class TestCalendarConnectPrompt:
    def test_personal_actions_scope_excludes_erp_read_tools(self):
        orch = TimetableAgent()
        schemas = orch._tool_schemas("student", tool_scope="personal_actions")
        names = {s["function"]["name"] for s in schemas}
        assert "sync_timetable_to_calendar" in names
        # Only the student's own timetable and calendar tools are reachable.
        assert names <= set(TIMETABLE_TOOL_REGISTRY) | set(calendar_mcp_registry())

    def test_connect_required_surfaced_when_calendar_not_linked(self, monkeypatch):
        # With no linked calendar, the direct sync reports calendar_not_connected →
        # a structured connect CTA, with no LLM or request for timetable details.
        monkeypatch.setattr(
            timetable_sync, "apply",
            lambda identity, **k: {"status": "calendar_not_connected", "message": "Not linked."},
        )
        orch = _no_llm_orch(monkeypatch)
        result = orch.run(
            query="add my timetable to my google calendar",
            identity={"role": "student", "erp_id": "S1"},
            tool_scope="personal_actions",
        )
        assert result["used_tools"] is True
        action = result["action_required"]
        assert action["type"] == "connect_required"
        assert action["provider"] == "google_calendar"
        assert action["connect_path"] == "/settings/calendar"
        assert "sync your classes automatically" in action["message"].lower()
        assert "sync your classes automatically" in result["answer"].lower()

    def test_sync_request_runs_sync_deterministically(self, monkeypatch):
        # An explicit sync request authorizes the idempotent write. The effective
        # timetable service resolves section/electives without another user turn.
        seen = {}

        def _apply(identity, **kwargs):
            seen.update({"identity": identity, **kwargs})
            return {
                "status": "synced",
                "created": 20,
                "updated": 0,
                "removed": 0,
            }

        monkeypatch.setattr(timetable_sync, "apply", _apply)
        orch = _no_llm_orch(monkeypatch)
        result = orch.run(
            query="can you sync my google calendar",
            identity={"role": "student", "erp_id": "S1"},
            tool_scope="personal_actions",
        )
        assert seen == {
            "identity": {"role": "student", "erp_id": "S1"},
            "async_mode": False,
        }
        assert result["used_tools"] is True
        assert "action_required" not in result
        assert "Google Calendar" in result["answer"]
        assert "20 created" in result["answer"]

    def test_confirmation_runs_the_sync_and_carries_no_connect_action(self, monkeypatch):
        # "yes" right after a calendar preview runs the write tool deterministically.
        called = {}

        def _apply(identity, **k):
            called.update({"synced": True, **k})
            return {"status": "queued", "message": "Sync started in the background."}

        monkeypatch.setattr(timetable_sync, "apply", _apply)
        orch = _no_llm_orch(monkeypatch)
        result = orch.run(
            query="yes",
            identity={"role": "student", "erp_id": "S1"},
            history=[{
                "role": "assistant",
                "content": "This will create 20 events on your Google Calendar. Confirm to proceed.",
            }],
            tool_scope="personal_actions",
        )
        assert called.get("synced") is True
        assert called["async_mode"] is False
        assert result["used_tools"] is True
        assert "action_required" not in result

    def test_preview_confirmation_surfaces_structured_confirm_action(self, monkeypatch):
        # A preview awaiting the student's go-ahead carries a structured
        # confirmation_required action (rendered as an inline Confirm button),
        # not just prose the student must answer by typing "confirm".
        monkeypatch.setattr(
            timetable_sync, "preview",
            lambda identity, **k: {"status": "confirmation_required", "class_count": 12},
        )
        orch = _orch_with_llm(
            monkeypatch,
            _msg(tool_calls=[_FakeToolCall("preview_timetable_sync")]),
            follow_up=(
                "This will create or update 12 recurring weekly events on your "
                "Google Calendar. Confirm to proceed."
            ),
        )
        result = orch.run(
            query="show me what that would do first",
            identity={"role": "student", "erp_id": "S1"},
            tool_scope="personal_actions",
        )
        assert result["used_tools"] is True
        action = result["action_required"]
        assert action["type"] == "confirmation_required"
        assert action["provider"] == "google_calendar"
        assert action["action"] == "sync_timetable"
        assert action["event_count"] == 12

    def test_no_tool_call_sets_used_tools_false(self, monkeypatch):
        # A non-calendar query has no decided tool, so it falls to the model path;
        # a model that emits no tool call yields used_tools False (curated fallback).
        orch = _orch_with_llm(monkeypatch, _msg(content="I can't do that.", tool_calls=None))
        result = orch.run(
            query="hello",
            identity={"role": "student", "erp_id": "S1"},
            tool_scope="personal_actions",
        )
        assert result["used_tools"] is False
        assert "action_required" not in result

    def test_unexpected_tool_argument_becomes_a_recoverable_tool_error(self, monkeypatch):
        orch = TimetableAgent()
        seen = []

        def fake_call_llm(messages, tools=None, tool_choice=None):
            seen.append(messages)
            if len(seen) == 1:
                return _response(_msg(tool_calls=[_FakeToolCall("check_my_schedule", '{"unexpected_param": "2026-11-20"}')]))
            return _response(_msg(content="Which day do you mean?"))

        monkeypatch.setattr(orch, "_call_llm", fake_call_llm)
        result = orch.run(query="am I free on friday", identity={"role": "student", "erp_id": "S1"})
        assert result["answer"] == "Which day do you mean?"
        tool_reply = seen[1][-1]
        assert tool_reply["role"] == "tool" and "Invalid arguments" in tool_reply["content"]

    def test_confirmation_requires_sync_tool_only_after_calendar_preview(self):
        preview_history = [{
            "role": "assistant",
            "content": "This will create 20 events on Google Calendar. Confirm to proceed.",
        }]

        assert _required_calendar_tool("yes", preview_history) == "sync_timetable_to_calendar"
        assert _required_calendar_tool("yes", []) is None

    def test_explicit_sync_request_needs_no_separate_confirmation(self):
        assert _required_calendar_tool("sync my time table", []) == "sync_timetable_to_calendar"
        assert _required_calendar_tool(
            "sync my Google Calendar", []
        ) == "sync_timetable_to_calendar"

    def test_timetable_details_follow_up_resumes_sync_without_manual_input(self):
        history = [{
            "role": "assistant",
            "content": (
                "To sync your timetable, I need your section and elective details."
            ),
        }]

        assert _required_calendar_tool(
            "fetch them from my timetable", history
        ) == "sync_timetable_to_calendar"

    def test_academic_calendar_lookup_does_not_select_personal_calendar_tool(self):
        assert _required_calendar_tool("When is the academic calendar deadline?", []) is None

    def test_timetable_edits_do_not_select_calendar_tools(self):
        edit_requests = [
            "move my Monday lecture to 3 PM",
            "add a lab on Friday to my timetable",
            "remove my Tuesday class",
        ]

        for request in edit_requests:
            assert _is_timetable_edit_intent(request)
            assert not _is_calendar_unsync_intent(request)
            assert _required_calendar_tool(request, []) is None

    def test_unsync_intent_detected_but_not_dispatched_without_confirmation(self):
        # A removal is a write: it is recognised, but never dispatched directly, so
        # nothing is deleted until the student confirms.
        assert _is_calendar_unsync_intent("remove my timetable from my google calendar")
        assert _is_calendar_unsync_intent("remove 2027 time table from my celender")
        assert _is_calendar_unsync_intent("remove timetable entrys from my calenders")
        assert not _is_calendar_unsync_intent("remove it")
        assert _is_calendar_unsync_intent(
            "remove it",
            [{"role": "assistant", "content": "Done — your timetable is synced to Google Calendar."}],
        )
        assert _is_calendar_unsync_intent("delete my classes from the calendar")
        assert _required_calendar_tool("remove my timetable from my calendar", []) is None
        assert _required_calendar_tool("remove 2027 time table from my celender", []) is None
        assert _required_calendar_tool("remove timetable entrys from my calenders", []) is None
        # An ordinary sync request is not mistaken for a removal.
        assert not _is_calendar_unsync_intent("add my timetable to my calendar")

    def test_unsync_confirmation_runs_unsync_tool(self, monkeypatch):
        # "yes" right after a removal prompt runs unsync deterministically -- and is
        # never mistaken for a sync (whose confirmation context the prompt also
        # matches). No LLM involved.
        called = {}

        def _unsync(identity, **k):
            called["unsynced"] = True
            return {"status": "unsynced", "removed": 7, "events_kept": False}

        monkeypatch.setattr(timetable_sync, "unsync", _unsync)
        orch = _no_llm_orch(monkeypatch)
        result = orch.run(
            query="yes",
            identity={"role": "student", "erp_id": "S1"},
            history=[{
                "role": "assistant",
                "content": (
                    "This will remove the timetable events AURA added to your "
                    "Google Calendar. Confirm to proceed and I'll clear them."
                ),
            }],
            tool_scope="personal_actions",
        )
        assert called.get("unsynced") is True
        assert result["used_tools"] is True
        assert "7" in result["answer"]

    def test_confirmation_after_sync_preview_never_triggers_unsync(self, monkeypatch):
        # Guard the disambiguation: a "yes" after an *add* preview must sync, not
        # unsync, even though both confirmation contexts mention Google Calendar.
        monkeypatch.setattr(
            timetable_sync, "unsync",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not unsync")),
        )
        monkeypatch.setattr(
            timetable_sync, "apply",
            lambda identity, **k: {"status": "queued", "message": "Sync started."},
        )
        orch = _no_llm_orch(monkeypatch)
        result = orch.run(
            query="yes",
            identity={"role": "student", "erp_id": "S1"},
            history=[{
                "role": "assistant",
                "content": (
                    "This will create or update 20 recurring weekly events on your "
                    "Google Calendar. Confirm to proceed."
                ),
            }],
            tool_scope="personal_actions",
        )
        assert result["used_tools"] is True


# ── test_calendar_phase4_mcp_chat ──

IST = ZoneInfo("Asia/Kolkata")

_TODAY_IST = datetime.now(IST).date()

_NEXT_MON = _TODAY_IST + timedelta(days=((0 - _TODAY_IST.weekday()) % 7 or 7))

FUTURE_MON = _NEXT_MON

FUTURE_WED = _NEXT_MON + timedelta(days=2)

FIXED_NOW = datetime(_NEXT_MON.year, _NEXT_MON.month, _NEXT_MON.day, 9, 0, tzinfo=IST) - timedelta(days=1)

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
    monkeypatch.setattr(directory_service, "_course_codes", lambda _person: {"IT314"})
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

class TestCalendarPhase4McpChat:
    def test_phase4_mcp_tools_role_gates_and_confirm_enforcement(self, isolated_env, monkeypatch):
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

        new_time = {
            "booking_id": bid,
            "new_start_at": f"{FUTURE_WED.isoformat()}T15:00:00+05:30",
            "new_end_at": f"{FUTURE_WED.isoformat()}T15:30:00+05:30",
            "reason": "Lab extended",
        }
        # The professor agreed to this time, so only the professor moves it.
        by_student = calendar_mcp_client.execute_phase4_mcp_tool("reschedule_appointment", new_time, _student(), confirm=True)
        assert by_student["status"] == "forbidden"
        resched = calendar_mcp_client.execute_phase4_mcp_tool("reschedule_appointment", new_time, _faculty(), confirm=True)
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

    def test_phase4_mcp_timeout_and_exception_paths(self, isolated_env, monkeypatch):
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

    def test_conversational_multiturn_faculty_booking_flow(self, isolated_env, monkeypatch):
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

    def test_conversational_group_slots_privacy_and_slot_pick(self, isolated_env, monkeypatch):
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

    def test_conversational_faculty_role_and_graph_no_rag_fallthrough(self, isolated_env, monkeypatch):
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

    def test_conversational_manage_appointment_reschedule_cancel_and_shared_events(self, isolated_env, monkeypatch):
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

        # The card of the moved booking has no task. Its buttons work all the same.
        card = resched_act["action_required"]
        assert "task_id" not in card
        press = {"bookingId": card["booking_id"], "bookingRevision": card["booking_revision"]}
        confirmed = agent.run(query="Confirm", identity=fac, calendar_action={**press, "decision": "confirm"})
        assert confirmed["action_required"]["status"] == "confirmed" and "Confirmed" in confirmed["answer"]
        outdated = agent.run(query="Cancel", identity=stu, calendar_action={**press, "bookingRevision": 0, "decision": "cancel"})
        assert "action_required" not in outdated
        press["bookingRevision"] = confirmed["action_required"]["booking_revision"]
        cancelled = agent.run(query="Cancel", identity=stu, calendar_action={**press, "decision": "cancel", "reason": "Ill"})
        assert cancelled["action_required"]["status"] == "cancelled"
        assert booking_service.get_booking_detail(stu, appt.booking_id).status.value.lower() == "cancelled"
        appt = booking_service.propose_booking(
            stu,
            booking_type="faculty_appointment",
            title="Midterm Review",
            start_at_iso=f"{FUTURE_WED.isoformat()}T15:30:00+05:30",
            end_at_iso=f"{FUTURE_WED.isoformat()}T16:00:00+05:30",
            host_query="FAC_MEHTA",
            create_meet_link=False,
        )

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

    def test_task_claim_atomicity_running_receipt_rejection_and_monitor_retries(self, isolated_env, monkeypatch):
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

        with token_vault._connect(immediate=True) as conn:
            conn.execute("UPDATE gcal_agent_tasks SET updated_at = ? WHERE task_id = ?",
                         ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(), task.task_id))
        assert task_store.claim_task_execution(task.task_id, "202401001", allow_retry=True).status == PlanStatus.RUNNING
        with pytest.raises(TaskStateError, match="running"):
            task_store.claim_task_execution(task.task_id, "202401001", allow_retry=True)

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

    def test_phase4_executor_all_actions_and_verifier_branches(self, isolated_env, monkeypatch):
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
            fac,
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

    def test_phase4_mcp_and_chat_edge_branches(self, isolated_env, monkeypatch):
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
