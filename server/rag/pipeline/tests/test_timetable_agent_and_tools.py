"""Consolidated timetable agent, tools, faculty lookup, schedule overlap,
change signal, date context, and read-routing tests."""

from __future__ import annotations

import datetime
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
from openai.types.chat import ChatCompletionMessageFunctionToolCall

from pipeline.aura_chat_graph import (
    PERSONAL_RECORDS_UNAVAILABLE_RESPONSE,
    AuraChatGraph,
    SimpleIdentity,
)
from pipeline.timetable import agent, service, tool_registry
from pipeline.timetable.agent import (
    SCOPE_PERSONAL,
    SCOPE_PUBLIC_TIMETABLE,
    TimetableAgent,
    is_cohort_timetable_query,
    is_own_timetable_query,
)
from pipeline.timetable.service import TimetableError, TimetableForbiddenError


class FakeDB:
    """In-memory stand-in for db.connection covering student and faculty queries."""

    def __init__(self):
        self.identity_map = {}
        self.master = []
        self.overrides = []

    def query(self, sql, params=()):
        sql_norm = " ".join(sql.split())
        if "FROM timetable_master" in sql_norm:
            if len(params) == 1:
                needle = params[0].upper()
                return [r for r in self.master if r["faculty_name"].upper() == needle]
            if len(params) == 2:
                year, sem = params[0], params[1]
                return [
                    r for r in self.master
                    if r["year"] == year and r["sem"] == sem and (r["sec"] is None or r["sec"] == "" or r["sec"] == "A")
                ]
            year, sem, sec = params[0], params[1], params[2]
            return [r for r in self.master if r["year"] == year and r["sem"] == sem and (r["sec"] == sec or r["sec"] is None)]
        if "FROM timetable_overrides" in sql_norm:
            erp_id = params[0]
            if "is_active = FALSE" in sql_norm:
                return [r for r in self.overrides
                        if r["erp_id"] == erp_id and r["id"] == params[1] and not r["is_active"]]
            return [r for r in self.overrides if r["erp_id"] == erp_id and r["is_active"]]
        if "FROM user_identity_map" in sql_norm:
            row = self.identity_map.get(params[0])
            return [row] if row else []
        if "FROM student_elective_selections" in sql_norm:
            return []
        raise AssertionError(f"Unexpected query: {sql_norm}")

    def execute(self, sql, params=()):
        sql_norm = " ".join(sql.split())
        if "INSERT INTO timetable_overrides" in sql_norm:
            (change_id, erp_id, kind, master_id, day_of_week, start_time, end_time,
             course_code, course_name, session_type, room, faculty_name, note) = params
            # TIME columns, which psycopg2 reads back as datetime.time.
            start_time, end_time = (t and datetime.time.fromisoformat(t) for t in (start_time, end_time))
            self.overrides.append(dict(
                id=change_id, erp_id=erp_id, kind=kind, master_id=master_id,
                day_of_week=day_of_week, start_time=start_time, end_time=end_time,
                course_code=course_code, course_name=course_name, session_type=session_type,
                room=room, faculty_name=faculty_name, note=note, is_active=True,
            ))
        elif "UPDATE timetable_overrides" in sql_norm:
            override_id, erp_id = params
            for r in self.overrides:
                if r["id"] == override_id and r["erp_id"] == erp_id:
                    r["is_active"] = "is_active = TRUE" in sql_norm
        else:
            raise AssertionError(f"Unexpected execute: {sql_norm}")


@pytest.fixture
def fake_db(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(service, "db_conn", db)
    return db


def _master_row(faculty_name="Dr. X", **overrides):
    row = dict(
        id=str(uuid.uuid4()), year=3, sem=5, sec="A", day_of_week=1,
        start_time="17:00", end_time="18:30", course_code="IT302",
        course_name="Computer Networks", session_type="lecture",
        room="Room 102", faculty_name=faculty_name,
        batch_raw="", branch="ICT", program="BTech", credits=3, course_type="core",
    )
    row.update(overrides)
    return row


def _cohort_student(erp_id="S1", year=3, sem=5, sec="A"):
    return {"role": "student", "erp_id": erp_id, "current_year": year, "current_sem": sem, "current_sec": sec}


# ── Timetable Tools & Override Isolation ─────────────────────────────────

def test_effective_timetable_returns_master_when_no_overrides(fake_db):
    fake_db.master.append(_master_row())
    result = service.get_effective_timetable(_cohort_student())
    assert len(result["timetable"]) == 1
    assert result["timetable"][0]["course_code"] == "IT302"
    assert result["timetable"][0]["is_custom"] is False


def test_apply_change_replace_only_affects_requesting_student(fake_db):
    master_row = _master_row()
    fake_db.master.append(master_row)

    service.apply_change(
        _cohort_student("S1"), kind="replace", day="Tuesday", start_time="17:00",
        course_code="IT302", room="Room 999",
    )

    # S1 sees the change...
    s1_view = service.get_effective_timetable(_cohort_student("S1"))
    assert s1_view["timetable"][0]["room"] == "Room 999"
    assert s1_view["timetable"][0]["is_custom"] is True

    # ...but S2, same cohort, does not.
    s2_view = service.get_effective_timetable(_cohort_student("S2"))
    assert s2_view["timetable"][0]["room"] == "Room 102"
    assert s2_view["timetable"][0]["is_custom"] is False


@pytest.mark.parametrize("change", [{"course_code": "IT302X"}, {"day": "Friday"}, {"start_time": "08:00", "end_time": "09:00"}])
def test_a_class_named_by_its_id_can_change_what_it_is_known_by(fake_db, change):
    row = _master_row()
    fake_db.master.append(row)
    asked = {"day": "Tuesday", "start_time": "17:00", "end_time": "18:30", "course_code": "IT302", **change}
    service.apply_change(_cohort_student("S1"), kind="replace", replaces=row["id"], **asked)
    (slot,) = service.get_effective_timetable(_cohort_student("S1"))["timetable"]
    assert slot["is_custom"] and {key: slot[key] for key in asked} == asked


def test_only_a_class_of_ones_own_timetable_can_be_named(fake_db):
    other = _master_row(sec="B")
    fake_db.master += [_master_row(), other]
    with pytest.raises(service.TimetableError):
        service.apply_change(_cohort_student("S1"), kind="replace", replaces=other["id"], day="Tuesday",
                             start_time="17:00", room="Room 1")
    assert fake_db.overrides == []


def test_agent_timetable_change_accepts_orchestrator_context(fake_db, monkeypatch):
    fake_db.master.append(_master_row())
    monkeypatch.setattr(
        tool_registry.timetable_sync,
        "resync_if_linked",
        lambda identity: {"status": "not_linked"},
    )

    result = tool_registry._handle_update_my_timetable(
        _cohort_student("S1"),
        kind="replace",
        day="Tuesday",
        start_time="17:00",
        course_code="IT302",
        room="Room 999",
        confirm=True,
        request_context=object(),
    )

    assert result["status"] == "applied"
    assert result["timetable"][0]["room"] == "Room 999"
    assert result["calendar_sync"]["status"] == "not_linked"


def test_clear_change_cannot_touch_another_students_override(fake_db):
    fake_db.master.append(_master_row())
    service.apply_change(_cohort_student("S1"), kind="replace", day="Tuesday", start_time="17:00",
                          course_code="IT302", room="Room 999")
    override_id = fake_db.overrides[0]["id"]

    # S2 attempting to clear S1's override should be a no-op (scoped by erp_id in SQL).
    service.clear_change(_cohort_student("S2"), override_id)
    assert fake_db.overrides[0]["is_active"] is True

    # S1 clearing their own override works.
    service.clear_change(_cohort_student("S1"), override_id)
    assert fake_db.overrides[0]["is_active"] is False


def test_change_can_be_taken_back_and_put_back(fake_db):
    student = _cohort_student("S1")
    added = service.apply_change(
        student, kind="add", day="Friday", start_time="16:00", end_time="17:00", course_name="Doubt Session",
    )
    assert service.clear_change(student, added["change_id"])["timetable"] == []

    with pytest.raises(service.TimetableError):
        service.restore_change(_cohort_student("S2"), added["change_id"])
    restored = service.restore_change(student, added["change_id"])
    assert [s["course_name"] for s in restored["timetable"]] == ["Doubt Session"]


def test_change_can_be_put_back_beside_another_class_that_day(fake_db):
    fake_db.master.append(_master_row(day_of_week=4, start_time="09:00", end_time="10:00"))
    student = _cohort_student("S1")
    added = service.apply_change(
        student, kind="add", day="Friday", start_time="16:00", end_time="17:00", course_name="Doubt Session",
    )
    service.clear_change(student, added["change_id"])

    restored = service.restore_change(student, added["change_id"])
    assert [s["start_time"] for s in restored["timetable"]] == ["09:00", "16:00"]


def test_change_is_not_put_back_over_a_newer_class(fake_db):
    student = _cohort_student("S1")
    slot = dict(kind="add", day="Friday", start_time="16:00", end_time="17:00")
    first = service.apply_change(student, course_name="Doubt Session", **slot)
    service.clear_change(student, first["change_id"])
    service.apply_change(student, course_name="Club Meeting", **slot)

    with pytest.raises(service.TimetableError) as clash:
        service.restore_change(student, first["change_id"])
    assert clash.value.status_code == 409


def test_add_new_slot_is_marked_custom_and_scoped(fake_db):
    service.apply_change(
        _cohort_student("S1"), kind="add", day="Friday", start_time="16:00", end_time="17:00",
        course_name="Extra Doubt Session", session_type="tutorial",
    )
    s1_view = service.get_effective_timetable(_cohort_student("S1"))
    assert len(s1_view["timetable"]) == 1
    assert s1_view["timetable"][0]["is_custom"] is True

    s2_view = service.get_effective_timetable(_cohort_student("S2"))
    assert s2_view["timetable"] == []


def test_non_student_role_is_rejected(fake_db):
    with pytest.raises(service.TimetableError):
        service.get_effective_timetable({"role": "faculty", "erp_id": "F1"})


def test_missing_cohort_fallback_to_common(fake_db):
    res = service.get_effective_timetable({"role": "student", "erp_id": "S3", "current_year": None,
                                          "current_sem": None, "current_sec": None})
    assert res["is_common"] is True
    assert res["needs_configuration"] is True


# ── Faculty Timetable Resolution ─────────────────────────────────────────

def faculty(erp_id="FAC_ABHISHEK.GUPTA", email=None, faculty_initials=None):
    return {"role": "faculty", "erp_id": erp_id, "email": email, "faculty_initials": faculty_initials}


def test_get_faculty_timetable_uses_initials_already_on_identity(fake_db):
    fake_db.master.append(_master_row(faculty_name="AG1"))
    result = service.get_faculty_timetable(faculty(faculty_initials="AG1"))
    assert result["faculty"] == "AG1"
    assert result["total_classes_per_week"] == 1
    assert result["timetable"][0]["course_code"] == "IT302"


def test_get_faculty_timetable_falls_back_to_db_cached_initials(fake_db):
    # Simulates the chat/agent path: identity carries no faculty_initials,
    # but user_identity_map already has it cached from a prior REST login.
    fake_db.master.append(_master_row(faculty_name="AG1"))
    fake_db.identity_map["FAC_ABHISHEK.GUPTA"] = {"faculty_initials": "AG1", "email": "abhishek.gupta@dau.ac.in"}
    result = service.get_faculty_timetable(faculty(faculty_initials=None))
    assert result["faculty"] == "AG1"
    assert result["total_classes_per_week"] == 1


def test_get_faculty_timetable_falls_back_to_reinference_from_email(fake_db):
    # Neither identity nor the DB row has faculty_initials cached yet --
    # re-derive it from FACULTY_INITIALS the same way login does.
    fake_db.master.append(_master_row(faculty_name="AG1"))
    fake_db.identity_map["FAC_ABHISHEK.GUPTA"] = {"faculty_initials": None, "email": None}
    result = service.get_faculty_timetable(
        faculty(faculty_initials=None, email="abhishek.gupta@dau.ac.in")
    )
    assert result["faculty"] == "AG1"
    assert result["total_classes_per_week"] == 1


def test_get_faculty_timetable_unresolvable_initials_returns_no_classes(fake_db):
    # A faculty member with no resolvable initials anywhere falls back to
    # matching on their raw erp_id (e.g. "FAC_UNKNOWN") -- which never
    # appears in timetable_master.faculty_name, so this safely comes back
    # as an empty schedule rather than raising or showing anyone else's.
    fake_db.master.append(_master_row(faculty_name="AG1"))
    result = service.get_faculty_timetable(faculty(erp_id="FAC_UNKNOWN", email="unknown@dau.ac.in"))
    assert result["total_classes_per_week"] == 0
    assert result["timetable"] == []


def test_get_faculty_timetable_rejects_student_role(fake_db):
    with pytest.raises(service.TimetableForbiddenError):
        service.get_faculty_timetable({"role": "student", "erp_id": "202301234"})


# ── check_my_schedule Interval Overlap ───────────────────────────────────

IST = service._IST
A_THURSDAY = datetime.datetime(2026, 9, 24, 10, 0, tzinfo=IST)  # fixed "now" for tests


def _slot(day_of_week, start, end, course_code="IT205", **extra):
    row = {
        "day_of_week": day_of_week, "day": service.day_name(day_of_week),
        "start_time": start, "end_time": end, "course_code": course_code,
        "course_name": "Networks", "session_type": "lecture", "room": "CEP-101",
        "faculty_name": "AG1",
    }
    row.update(extra)
    return row


def _student():
    return {"role": "student", "erp_id": "S1"}


def _faculty():
    return {"role": "faculty", "erp_id": "FAC_X"}


class TestCheckMySchedule:
    @pytest.fixture(autouse=True)
    @staticmethod
    def _patch_lookups(monkeypatch):
        """Isolate check_my_schedule's own logic (day resolution, overlap check,
        role dispatch) from get_effective_timetable/get_faculty_timetable's own
        DB-querying logic, which is covered by its own tests elsewhere."""
        week = {
            "timetable": [
                _slot(0, "09:00", "10:00", course_code="IT101"),   # Monday
                _slot(4, "10:00", "11:30", course_code="IT205"),   # Friday
                _slot(4, "14:00", "15:30", course_code="IT301"),   # Friday, overlaps 14-16
                _slot(4, "16:00", "17:00", course_code="IT302"),   # Friday, right after the window
            ],
        }
        monkeypatch.setattr(service, "get_effective_timetable", lambda identity: week)
        monkeypatch.setattr(service, "get_faculty_timetable", lambda identity: {**week, "faculty": "AG1"})
        return week


    # ── Day resolution ───────────────────────────────────────────────────────

    def test_explicit_weekday_name(self):
        result = service.check_my_schedule(_student(), day="Friday", now=A_THURSDAY)
        assert result["day"] == "Friday"
        assert [c["course_code"] for c in result["classes"]] == ["IT205", "IT301", "IT302"]


    def test_weekday_name_case_insensitive_and_abbreviated(self):
        assert service.check_my_schedule(_student(), day="friday", now=A_THURSDAY)["day"] == "Friday"
        assert service.check_my_schedule(_student(), day="Fri", now=A_THURSDAY)["day"] == "Friday"


    def test_today_resolves_from_the_supplied_now(self):
        result = service.check_my_schedule(_student(), day="today", now=A_THURSDAY)
        assert result["day"] == "Thursday"  # A_THURSDAY is a Thursday
        assert result["classes"] == []


    def test_omitting_day_defaults_to_today(self):
        result = service.check_my_schedule(_student(), now=A_THURSDAY)
        assert result["day"] == "Thursday"


    def test_tomorrow_resolves_relative_to_now(self):
        result = service.check_my_schedule(_student(), day="tomorrow", now=A_THURSDAY)
        assert result["day"] == "Friday"
        assert len(result["classes"]) == 3


    def test_tomorrow_wraps_sunday_to_monday(self):
        a_sunday = datetime.datetime(2026, 9, 27, 10, 0, tzinfo=IST)
        result = service.check_my_schedule(_student(), day="tomorrow", now=a_sunday)
        assert result["day"] == "Monday"
        assert [c["course_code"] for c in result["classes"]] == ["IT101"]


    def test_unrecognised_day_raises_clear_error(self):
        with pytest.raises(TimetableError, match="Could not understand the day"):
            service.check_my_schedule(_student(), day="someday", now=A_THURSDAY)


    # ── Window / free-busy check ─────────────────────────────────────────────

    def test_no_window_just_lists_the_day(self):
        result = service.check_my_schedule(_student(), day="Friday", now=A_THURSDAY)
        assert "free" not in result and "window" not in result


    def test_free_window_with_no_conflicts(self):
        result = service.check_my_schedule(
            _student(), day="Friday", start_time="11:30", end_time="14:00", now=A_THURSDAY
        )
        assert result["free"] is True
        assert result["conflicts"] == []


    def test_busy_window_reports_the_conflicting_class(self):
        """The exact reported case: 'am I free Friday between 2 and 4'."""
        result = service.check_my_schedule(
            _student(), day="Friday", start_time="14:00", end_time="16:00", now=A_THURSDAY
        )
        assert result["free"] is False
        assert [c["course_code"] for c in result["conflicts"]] == ["IT301"]


    def test_partial_overlap_at_either_edge_counts_as_a_conflict(self):
        # window ends exactly when IT301 starts -> no overlap
        result = service.check_my_schedule(
            _student(), day="Friday", start_time="12:00", end_time="14:00", now=A_THURSDAY
        )
        assert result["free"] is True
        # window starts one minute before IT301 ends -> overlap
        result = service.check_my_schedule(
            _student(), day="Friday", start_time="15:29", end_time="17:30", now=A_THURSDAY
        )
        assert result["free"] is False
        assert {c["course_code"] for c in result["conflicts"]} == {"IT301", "IT302"}


    def test_window_fully_inside_a_class_is_a_conflict(self):
        result = service.check_my_schedule(
            _student(), day="Friday", start_time="14:15", end_time="14:45", now=A_THURSDAY
        )
        assert result["free"] is False


    def test_only_start_time_given_is_a_usage_error(self):
        with pytest.raises(TimetableError, match="both start_time and end_time"):
            service.check_my_schedule(_student(), day="Friday", start_time="14:00", now=A_THURSDAY)


    def test_only_end_time_given_is_a_usage_error(self):
        with pytest.raises(TimetableError, match="both start_time and end_time"):
            service.check_my_schedule(_student(), day="Friday", end_time="16:00", now=A_THURSDAY)


    def test_end_before_start_is_rejected(self):
        with pytest.raises(TimetableError, match="end_time must be after start_time"):
            service.check_my_schedule(
                _student(), day="Friday", start_time="16:00", end_time="14:00", now=A_THURSDAY
            )


    def test_end_equal_start_is_rejected(self):
        with pytest.raises(TimetableError, match="end_time must be after start_time"):
            service.check_my_schedule(
                _student(), day="Friday", start_time="14:00", end_time="14:00", now=A_THURSDAY
            )


    @pytest.mark.parametrize("bad_time", ["2pm", "14:00pm", "25:00", "9:5", "not-a-time"])
    def test_malformed_time_is_rejected(self, bad_time):
        with pytest.raises(TimetableError, match="24-hour"):
            service.check_my_schedule(
                _student(), day="Friday", start_time=bad_time, end_time="16:00", now=A_THURSDAY
            )


    # ── Role dispatch ────────────────────────────────────────────────────────

    def test_faculty_uses_teaching_schedule(self):
        result = service.check_my_schedule(_faculty(), day="Friday", now=A_THURSDAY)
        assert result["day"] == "Friday"
        assert len(result["classes"]) == 3


    def test_other_roles_are_rejected(self):
        with pytest.raises(TimetableForbiddenError):
            service.check_my_schedule({"role": "admin", "erp_id": "A1"}, now=A_THURSDAY)


    # ── Tool registration and the handler wrapper ────────────────────────────

    def test_tool_is_registered_for_students_and_faculty(self):
        assert "check_my_schedule" in tool_registry.TOOL_REGISTRY
        tool = tool_registry.TOOL_REGISTRY["check_my_schedule"]
        assert set(tool.allowed_roles) == {"student", "faculty"}
        assert "check_my_schedule" not in tool_registry.PUBLIC_TOOL_NAMES  # personal, not a public lookup


    def test_handler_supplies_now_itself_not_from_the_model(self, monkeypatch):
        """The model must never be able to spoof 'today' via a tool argument --
        only day/start_time/end_time are in the tool's schema (no 'now' param)."""
        schema_props = tool_registry.CHECK_MY_SCHEDULE.parameters["properties"]
        assert "now" not in schema_props

        seen = {}

        def fake_check(identity, now=None, **kw):
            seen["now"] = now
            return {"day": "Friday", "classes": []}

        monkeypatch.setattr(service, "check_my_schedule", fake_check)
        tool_registry._handle_check_my_schedule(_student(), day="Friday")
        assert isinstance(seen["now"], datetime.datetime) and seen["now"].tzinfo is not None


    def test_handler_drops_request_context_and_forwards_other_kwargs(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(
            service, "check_my_schedule",
            lambda identity, **kw: seen.update(kw) or {"day": "Friday", "classes": []},
        )
        tool_registry._handle_check_my_schedule(
            _student(), day="Friday", start_time="14:00", end_time="16:00", request_context=object()
        )
        assert "request_context" not in seen
        assert seen["day"] == "Friday" and seen["start_time"] == "14:00"


    def test_handler_turns_timetable_error_into_an_error_dict_not_a_raise(self, monkeypatch):
        monkeypatch.setattr(
            service, "check_my_schedule",
            lambda identity, **kw: (_ for _ in ()).throw(TimetableError("bad day")),
        )
        result = tool_registry._handle_check_my_schedule(_student(), day="whenever")
        assert result == {"error": "bad day"}


    # ── End to end through TimetableAgent.run() ──────────────────────────────

    def test_agent_calls_check_my_schedule_for_a_free_busy_question(self, monkeypatch):
        """The exact reported case, through the full agent.run() round trip:
        the model calls check_my_schedule with parsed args, the tool computes a
        definite answer in code, and that answer reaches the follow-up call."""
        import types
        from openai.types.chat import ChatCompletionMessageFunctionToolCall

        from pipeline.timetable.agent import SCOPE_PERSONAL, TimetableAgent

        monkeypatch.setattr(service, "check_my_schedule", lambda identity, **kw: {
            "day": "Friday", "window": {"start_time": "14:00", "end_time": "16:00"},
            "free": False, "conflicts": [_slot(4, "14:00", "15:30", course_code="IT301")],
            "classes": [],
        })

        orch = TimetableAgent()
        tool_call = ChatCompletionMessageFunctionToolCall(
            id="c1", type="function",
            function=dict(
                name="check_my_schedule",
                arguments='{"day": "Friday", "start_time": "14:00", "end_time": "16:00"}',
            ),
        )
        calls = []

        def fake_call_llm(messages, tools=None, tool_choice=None):
            calls.append(messages)
            if len(calls) == 1:
                # First call: confirm check_my_schedule was offered to the model.
                names = {t["function"]["name"] for t in tools}
                assert "check_my_schedule" in names
                return types.SimpleNamespace(choices=[types.SimpleNamespace(
                    message=types.SimpleNamespace(content=None, tool_calls=[tool_call])
                )])
            # Second call: the tool's exact result must be visible as a tool message.
            tool_msg = next(m for m in messages if m.get("role") == "tool")
            assert '"free": false' in tool_msg["content"]
            assert "IT301" in tool_msg["content"]
            return types.SimpleNamespace(choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content="You're not free then -- IT301 runs 14:00-15:30.")
            )])

        monkeypatch.setattr(orch, "_call_llm", fake_call_llm)
        result = orch.run(
            query="am i free on friday between 2 to 4",
            identity=_student(),
            tool_scope=SCOPE_PERSONAL,
        )
        assert result["used_tools"] is True
        assert "IT301" in result["answer"]


# ── Timetable Change Signal ──────────────────────────────────────────────

IDENTITY = {"erp_id": "202301234", "role": "student", "dept": "ICT"}


def _tool_call(call_id: str, name: str, arguments: str = "{}"):
    call = MagicMock()
    call.id = call_id
    call.function.name = name
    call.function.arguments = arguments
    return call


def _llm_response(tool_calls=None, content=""):
    msg = MagicMock()
    msg.tool_calls = tool_calls
    msg.content = content
    resp = MagicMock()
    resp.choices = [MagicMock(message=msg)]
    return resp


def _run_with_tool_call(monkeypatch, tool_name, tool_result, arguments="{}"):
    orch = TimetableAgent()
    tool_msg_response = _llm_response(
        tool_calls=[_tool_call("call_1", tool_name, arguments)]
    )
    follow_up_response = _llm_response(content="Done.")

    call_count = {"n": 0}

    def fake_call_llm(self, messages, tools=None, tool_choice=None):
        call_count["n"] += 1
        return tool_msg_response if call_count["n"] == 1 else follow_up_response

    with patch.object(TimetableAgent, "_call_llm", fake_call_llm), \
         patch(
             "pipeline.timetable.agent.TIMETABLE_TOOL_REGISTRY",
             {tool_name: MagicMock(allowed_roles=["student"], handler=lambda identity, **kw: tool_result)},
         ), \
         patch.object(orch, "_tool_schemas", return_value=[{"type": "function", "function": {"name": tool_name}}]):
        return orch.run(query="add IT302 Monday 5pm", identity=IDENTITY, tool_scope="personal_actions")


def test_applied_update_sets_timetable_changed():
    result = _run_with_tool_call(
        None, "update_my_timetable", {"status": "applied", "slot": {}},
    )
    assert result.get("timetable_changed") is True


def test_saved_elective_selection_sets_timetable_changed():
    # save_my_elective_selections uses "saved"/"reset", not "applied" --
    # both must count as success.
    result = _run_with_tool_call(
        None, "save_my_elective_selections", {"status": "saved", "timetable": {}},
    )
    assert result.get("timetable_changed") is True


def test_updated_cohort_sets_timetable_changed():
    result = _run_with_tool_call(
        None, "set_my_cohort", {"status": "updated", "cohort": {}},
    )
    assert result.get("timetable_changed") is True


def test_confirmation_required_does_not_set_timetable_changed():
    # First call of a confirm-gated tool -- nothing actually applied yet.
    result = _run_with_tool_call(
        None, "update_my_timetable", {"status": "confirmation_required", "preview": {}},
    )
    assert "timetable_changed" not in result
    assert result["action_required"]["provider"] == "aura_timetable"
    assert result["action_required"]["action"] == "edit_timetable"
    assert "Google Calendar" not in result["action_required"]["message"]


def test_tool_error_does_not_set_timetable_changed():
    result = _run_with_tool_call(
        None, "update_my_timetable", {"error": "Slot conflicts with an existing class."},
    )
    assert "timetable_changed" not in result


def test_read_only_tool_does_not_set_timetable_changed():
    result = _run_with_tool_call(
        None, "get_my_timetable", {"status": "ok", "timetable": []},
    )
    assert "timetable_changed" not in result


# ── Timetable Date Context ───────────────────────────────────────────────

def _response(message):
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


def _msg(content=None, tool_calls=None):
    return types.SimpleNamespace(content=content, tool_calls=tool_calls)


def _capturing_agent(monkeypatch, first_message, follow_up="Here's your answer."):
    orch = TimetableAgent()
    captured = []

    def fake_call_llm(messages, tools=None, tool_choice=None):
        captured.append([dict(m) for m in messages])
        return _response(first_message if len(captured) == 1 else _msg(content=follow_up))

    monkeypatch.setattr(orch, "_call_llm", fake_call_llm)
    return orch, captured


class _FakeDateTime(datetime.datetime):
    """Fixes "now" to a known instant so the injected message is assertable."""
    _fixed = datetime.datetime(2026, 9, 24, 14, 32, tzinfo=agent._IST)  # a Thursday

    @classmethod
    def now(cls, tz=None):
        return cls._fixed.astimezone(tz) if tz else cls._fixed


def test_date_context_message_present_and_second_in_the_list(monkeypatch):
    monkeypatch.setattr(agent.datetime, "datetime", _FakeDateTime)
    orch, captured = _capturing_agent(monkeypatch, _msg(content="No tools needed."))
    orch.run(query="what do I have today", identity={"erp_id": "S1", "role": "student"})

    messages = captured[0]
    assert messages[0]["role"] == "system"  # PERSONAL_SYSTEM_PROMPT stays first (cacheable)
    assert messages[1]["role"] == "system"
    assert "Thursday, 2026-09-24, 14:32" in messages[1]["content"]
    assert "IST" in messages[1]["content"]


def test_date_context_reflects_current_time_not_a_stale_snapshot(monkeypatch):
    """A module-level constant computed once at import time would go stale;
    it must be recomputed on every run() call."""
    orch, captured = _capturing_agent(monkeypatch, _msg(content="No tools needed."))

    monkeypatch.setattr(
        agent.datetime, "datetime",
        type("D1", (_FakeDateTime,), {
            "_fixed": datetime.datetime(2026, 9, 24, 9, 0, tzinfo=agent._IST)
        }),
    )
    orch.run(query="what do I have today", identity={"erp_id": "S1", "role": "student"})

    monkeypatch.setattr(
        agent.datetime, "datetime",
        type("D2", (_FakeDateTime,), {
            "_fixed": datetime.datetime(2026, 9, 25, 9, 0, tzinfo=agent._IST)
        }),
    )
    orch.run(query="what do I have today", identity={"erp_id": "S1", "role": "student"})

    assert "2026-09-24" in captured[0][1]["content"]
    assert "2026-09-25" in captured[1][1]["content"]


def test_date_context_present_for_public_cohort_scope_too(monkeypatch):
    monkeypatch.setattr(agent.datetime, "datetime", _FakeDateTime)
    orch, captured = _capturing_agent(monkeypatch, _msg(content="No tools needed."))
    orch.run(
        query="timetable for btech ict sem 3 section A",
        identity={"erp_id": "S1", "role": "student"},
        tool_scope="public_timetable",
    )
    assert "2026-09-24" in captured[0][1]["content"]


def test_date_context_survives_into_the_follow_up_call_after_a_tool_result(monkeypatch):
    """The same messages list (with the date message) is reused for the
    second LLM call that composes the final answer from tool results."""
    monkeypatch.setattr(agent.datetime, "datetime", _FakeDateTime)
    tool_call = ChatCompletionMessageFunctionToolCall(
        id="c1", type="function",
        function=dict(name="get_my_timetable", arguments="{}"),
    )
    orch, captured = _capturing_agent(
        monkeypatch, _msg(tool_calls=[tool_call]), follow_up="You have IT205 today."
    )
    monkeypatch.setattr(
        agent.TIMETABLE_TOOL_REGISTRY["get_my_timetable"], "handler",
        lambda identity, **kw: {"timetable": [], "cohort": {}},
    )
    result = orch.run(
        query="what do I have today", identity={"erp_id": "S1", "role": "student"},
        tool_scope=SCOPE_PERSONAL,
    )
    assert result["answer"] == "You have IT205 today."
    assert len(captured) == 2
    follow_up_messages = captured[1]
    assert any(
        m["role"] == "system" and "2026-09-24" in m.get("content", "")
        for m in follow_up_messages
    )


# ── Timetable Read Routing ───────────────────────────────────────────────

def _fake_self(run_return, calls):
    def run(**kwargs):
        calls.append(kwargs)
        return run_return

    return types.SimpleNamespace(
        timetable_agent=types.SimpleNamespace(run=run),
        _tool_role=AuraChatGraph._tool_role,
    )


def _state(query, role="student"):
    return {
        "query": query,
        "identity": SimpleIdentity({"role": role, "erp_id": "S1"}),
        "history": [],
    }


def test_timetable_patterns():
    assert is_own_timetable_query("what is my time table?")
    assert is_own_timetable_query("do I have labs tomorrow")
    assert not is_own_timetable_query("my timetable for ICT 1st year")
    assert is_cohort_timetable_query("timetable for btech ict sem 3 section A")
    assert is_cohort_timetable_query("my timetable for ICT 1st year")
    assert not is_cohort_timetable_query("exam schedule for ICT")
    assert not is_cohort_timetable_query("what is the fee for btech ict")


@pytest.mark.parametrize("query", [
    # The exact bug report: adjectives between "my" and "timetable" broke the
    # old tight-adjacency regex.
    "Show my full weekly timetable",
    "give me my complete weekly schedule",
    "my updated class schedule please",
    # Relative-day and "what do I have" phrasings with no "classes" word.
    "what do I have today",
    "what do I have tomorrow",
    "what do I have going on this week",
    "am I free tomorrow",
    "am I free on Friday afternoon",
    "today's timetable",
    "tomorrow's classes",
    "my classes on Wednesday",
    # Count / location / next-class questions.
    "how many classes do I have this week",
    "how many labs do I have on Wednesday",
    "when is my next class",
    "when's my next lecture",
    "which room is my DBMS class in",
    "where is my next lab",
    "what's on my schedule",
    "what does my day look like",
    "what does my week look like",
])
def test_broadened_own_schedule_phrasings_now_route_to_the_agent(query):
    assert is_own_timetable_query(query), query


@pytest.mark.parametrize("query", [
    # Curriculum / registration / grading mention "classes" but are not
    # "what's on my calendar" -- must stay on the RAG path.
    "classes required for my programme",
    "what classes are in my curriculum",
    "how do I choose my classes for next semester",
    "how do I register for my electives",
    "what are the prerequisites for my classes",
    "what is the grading policy for my classes",
    # Unrelated personal-data / general questions, unaffected by the widening.
    "what is my cgpa",
    "who is the convener of the programming club",
    "what is the fee for btech ict",
    "what is the anti-ragging policy",
    "exam schedule for ICT",
])
def test_broadened_pattern_still_excludes_non_schedule_questions(query):
    assert not is_own_timetable_query(query), query


def test_own_timetable_routes_to_personal_scope():
    calls = []
    fake = _fake_self({"used_tools": True, "tool_succeeded": True, "answer": "Mon 9:00 IT205"}, calls)
    out = AuraChatGraph._n_timetable_read(fake, _state("what is my timetable"))
    assert out["result"]["answer"] == "Mon 9:00 IT205"
    assert out["result"]["is_personal_data"] is True
    assert calls[0]["tool_scope"] == SCOPE_PERSONAL


def test_cohort_timetable_routes_to_public_scope():
    calls = []
    fake = _fake_self({"used_tools": True, "tool_succeeded": True, "answer": "Tue 10:00 IT301"}, calls)
    out = AuraChatGraph._n_timetable_read(
        fake, _state("timetable for btech ict sem 3 section A", role="faculty")
    )
    assert out["result"]["answer"] == "Tue 10:00 IT301"
    assert out["result"]["is_personal_data"] is False
    assert calls[0]["tool_scope"] == SCOPE_PUBLIC_TIMETABLE


def test_general_questions_never_reach_the_agent():
    calls = []
    fake = _fake_self({"used_tools": True, "answer": "x"}, calls)
    for query in (
        "who is the convener of the programming club",
        "who is Aditya Tatu",
        "what is the fee for btech ict",
        "what is the anti-ragging policy",
        "what is my cgpa",
    ):
        out = AuraChatGraph._n_timetable_read(fake, _state(query))
        assert out.get("result") is None, query
    assert calls == []


def test_guest_never_reaches_the_agent():
    calls = []
    fake = _fake_self({"used_tools": True, "answer": "x"}, calls)
    out = AuraChatGraph._n_timetable_read(fake, _state("what is my timetable", role="guest"))
    assert out.get("result") is None
    assert calls == []


def test_answer_without_tool_call_is_discarded():
    calls = []
    fake = _fake_self({"used_tools": False, "answer": "You have IT205 on Monday."}, calls)
    out = AuraChatGraph._n_timetable_read(fake, _state("what is my timetable"))
    assert out.get("result") is None


def test_failed_cohort_lookup_falls_through_to_rag():
    calls = []
    fake = _fake_self(
        {"used_tools": True, "tool_succeeded": False, "answer": "Not available."}, calls
    )
    out = AuraChatGraph._n_timetable_read(fake, _state("schedule for 2nd year MnC section B"))
    assert out.get("result") is None


def test_agent_reports_no_tool_run(monkeypatch):
    agent = TimetableAgent()
    message = types.SimpleNamespace(content="You have IT205 on Monday.", tool_calls=None)
    response = types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])
    monkeypatch.setattr(agent, "_call_llm", lambda *a, **k: response)
    result = agent.run(
        query="what is my timetable",
        identity={"erp_id": "S1", "role": "student"},
        tool_scope=SCOPE_PERSONAL,
    )
    assert result["used_tools"] is False


def test_public_scope_only_exposes_cohort_lookup():
    names = {
        s["function"]["name"]
        for s in TimetableAgent()._tool_schemas("student", tool_scope=SCOPE_PUBLIC_TIMETABLE)
    }
    assert names == {"get_cohort_timetable"}


def _personal_state(query_type, target="self", fields=("cgpa",)):
    state = _state("what is my cgpa")
    state["query_type"] = query_type
    state["classification"] = {"target": target, "record_fields": list(fields)}
    return state


def test_personal_records_are_unavailable():
    out = AuraChatGraph._n_personal_data(types.SimpleNamespace(), _personal_state("PERSONAL"))
    assert out["result"]["answer"] == PERSONAL_RECORDS_UNAVAILABLE_RESPONSE
    assert out["result"]["sources"] == []


def test_mixed_query_keeps_public_half_without_records():
    out = AuraChatGraph._n_personal_data(types.SimpleNamespace(), _personal_state("MIXED"))
    assert out.get("result") is None
    assert "grades, attendance" in out["prefix_parts"][0]


def test_another_persons_records_are_unavailable():
    out = AuraChatGraph._n_personal_data(
        types.SimpleNamespace(), _personal_state("PERSONAL", target="Rahul", fields=()))
    assert out["result"]["answer"] == PERSONAL_RECORDS_UNAVAILABLE_RESPONSE


def test_class_aggregates_are_unavailable():
    out = AuraChatGraph._n_personal_data(
        types.SimpleNamespace(), _personal_state("AGGREGATE", target=None))
    assert out["result"]["answer"] == PERSONAL_RECORDS_UNAVAILABLE_RESPONSE


def test_own_question_without_record_fields_continues():
    out = AuraChatGraph._n_personal_data(
        types.SimpleNamespace(), _personal_state("PERSONAL", target="S1", fields=()))
    assert out.get("result") is None
    assert out["is_personal"] is True

