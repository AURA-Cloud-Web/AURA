"""Whose word a meeting needs, and what happens to a request or a change that is never finished."""
import datetime
import threading
from pathlib import Path

import pytest

from db import connection
from pipeline.google_calendar import reader, writer
from pipeline.timetable import booking_service, booking_store, directory_service, notification_coordinator, service
from pipeline.timetable.booking_schemas import BookingStatus, DirectoryParticipant

MIGRATIONS = Path(connection.__file__).parent / "migrations"
NOW = datetime.datetime(2030, 5, 1, 9, 0, tzinfo=datetime.timezone.utc)
PEOPLE = {person.erp_id: person for person in (
    DirectoryParticipant(erp_id="PROF1", role="faculty", display_name="Prof. One", email="one@dau.ac.in"),
    DirectoryParticipant(erp_id="PROF2", role="faculty", display_name="Prof. Two", email="two@dau.ac.in"),
    DirectoryParticipant(erp_id="S1", role="student", display_name="Student One", email="s1@dau.ac.in"),
    DirectoryParticipant(erp_id="S2", role="student", display_name="Student Two", email="s2@dau.ac.in"),
    DirectoryParticipant(erp_id="S3", role="student", display_name="Student Three", email="s3@dau.ac.in"),
)}


def who(erp_id):
    return {"erp_id": erp_id, "role": PEOPLE[erp_id].role}


@pytest.fixture(params=["sqlite", "postgres"], autouse=True)
def bookings(request, tmp_path, monkeypatch):
    if request.param == "postgres":
        request.getfixturevalue("postgres_db")
        for name in ("020_google_calendar_tables", "023_calendar_agent_tasks", "024_calendar_phase3_goals",
                     "025_calendar_phase4_coordination"):
            connection.execute((MIGRATIONS / f"{name}.sql").read_text(encoding="utf-8"))
    else:
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "bookings.db"))
    booking_store._INITIALIZED_DBS.clear()
    monkeypatch.setattr(booking_store, "_now_utc", lambda: NOW)
    monkeypatch.setattr(directory_service, "resolve_participant", lambda q, **_: PEOPLE[str(q)])
    monkeypatch.setattr(directory_service, "resolve_faculty", lambda q, **_: PEOPLE[str(q)])
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access",
                        lambda identity, faculty: (faculty == "PROF1" or identity["erp_id"] == "S2", "Not your teacher."))
    monkeypatch.setattr(service, "get_faculty_timetable", lambda _: {"slots": []})
    monkeypatch.setattr(service, "get_effective_timetable", lambda _: {"slots": []})
    monkeypatch.setattr(reader, "list_free_busy_normalized",
                        lambda *a, **k: {"status": "ok", "completeness": "complete", "busy": [], "warnings": []})
    monkeypatch.setattr(notification_coordinator, "notify_booking_participants", lambda *a, **k: [])
    monkeypatch.setattr(notification_coordinator, "notify_user", lambda *a, **k: None)
    yield request.param
    booking_store._INITIALIZED_DBS.clear()


class Google:
    """One event in someone's Google Calendar."""

    def __init__(self, monkeypatch):
        self.event, self.calls, self.during_patch = None, [], lambda: None
        monkeypatch.setattr(writer, "authorize_booking_write_owner",
                            lambda *a, **k: {"authorized": True, "write_owner_erp_id": "PROF1"})
        for name in ("create_single_event", "patch_single_event", "delete_single_event", "verify_single_event"):
            monkeypatch.setattr(writer, name, getattr(self, name))

    def create_single_event(self, owner, **fields):
        self.event = {"id": "g1", "etag": "1", "start": fields["start_iso"], "end": fields["end_iso"]}
        return dict(self.event)

    def patch_single_event(self, owner, **fields):
        self.calls.append(("patch", fields))
        if fields.get("start_iso"):
            self.event |= {"start": fields["start_iso"], "end": fields["end_iso"]}
        self.during_patch()
        return dict(self.event)

    def delete_single_event(self, owner, **fields):
        self.calls.append(("delete", fields))
        self.event = None

    def verify_single_event(self, owner, **fields):
        return dict(self.event) if self.event else None


def at(hour, day=8):
    return f"2030-05-{day:02}T{hour:02}:00:00+05:30"


def ask(who_asks, hour=14, *, host="PROF1", people=(), kind="faculty_appointment", now=NOW, day=8):
    return booking_service.propose_booking(
        who(who_asks), booking_type=kind, title="Talk", start_at_iso=at(hour, day), end_at_iso=at(hour, day)[:14] + "30:00+05:30",
        host_query=host, participants=list(people) or None, now=now)


def group(who_asks, people, hour=14):
    return ask(who_asks, hour, host=None, people=people, kind="group_meeting")


def confirm(erp_id, booking, **kw):
    return booking_service.confirm_booking(who(erp_id), booking.booking_id, now=NOW, **{"sync_to_google": False, **kw})


def move(erp_id, booking, hour, **kw):
    return booking_service.reschedule_booking(
        who(erp_id), booking.booking_id, new_start_at_iso=at(hour), new_end_at_iso=at(hour)[:14] + "30:00+05:30", now=NOW,
        **{"sync_to_google": False, **kw})


def read(booking, erp_id=None):
    return booking_store.get_appointment(booking.booking_id, erp_id or booking.organizer_erp_id)


def test_a_professor_in_a_group_meeting_has_to_agree():
    meeting = group("S1", ["PROF1", "S2"])
    with pytest.raises(booking_store.BookingForbiddenError, match="Prof. One has to accept"):
        confirm("S1", meeting)
    assert booking_service.actions_for(read(meeting), "S1") == ["reschedule", "cancel"]
    assert booking_service.actions_for(read(meeting), "PROF1") == ["confirm", "decline"]
    assert booking_service.actions_for(read(meeting), "S2") == ["decline"]
    assert confirm("PROF1", meeting).status == BookingStatus.CONFIRMED


def test_every_professor_has_to_agree():
    meeting = group("S2", ["PROF1", "PROF2"])
    first = confirm("PROF1", meeting)
    assert first.status == BookingStatus.PENDING_CONFIRMATION and "Prof. Two" in first.warnings[0]
    with pytest.raises(booking_store.BookingForbiddenError, match="Prof. Two"):
        confirm("S2", meeting)
    assert confirm("PROF2", meeting).status == BookingStatus.CONFIRMED


def test_a_professor_without_a_tie_to_the_student_cannot_be_invited():
    with pytest.raises(booking_store.BookingForbiddenError, match="Not your teacher"):
        group("S1", ["PROF2"])
    with pytest.raises(booking_store.BookingForbiddenError, match="Not your teacher"):
        ask("S1", people=["PROF2"])


def test_students_can_still_meet_without_a_professor():
    assert confirm("S1", group("S1", ["S2"])).status == BookingStatus.CONFIRMED


def test_a_professor_cannot_be_added_to_an_agreed_meeting():
    meeting = confirm("S1", group("S1", ["S2"]))
    prof = {"erp_id": "PROF1", "display_name": "Prof. One", "needs_acceptance": True}
    with pytest.raises(booking_store.BookingStateError):
        booking_store.update_appointment_details(meeting.booking_id, "S1", add_participants=[prof])
    pending = group("S1", ["S2"], hour=16)
    booking_store.update_appointment_details(pending.booking_id, "S1", add_participants=[prof])
    with pytest.raises(booking_store.BookingForbiddenError, match="Prof. One"):
        confirm("S1", pending)


def test_declining_frees_the_time():
    meeting = confirm("S1", group("S1", ["S2", "S3"]))
    with pytest.raises(booking_store.BookingConflictError):
        group("S2", ["S3"])
    declined = booking_service.decline_booking(who("S2"), meeting.booking_id, now=NOW)
    assert declined.status == BookingStatus.CONFIRMED
    assert booking_service.actions_for(declined, "S2") == []
    assert ask("S2").status == BookingStatus.PENDING_CONFIRMATION
    # A later move does not take their time again.
    assert move("S1", meeting, 17).status == BookingStatus.RESCHEDULED
    assert ask("S2", 17, host="PROF2").status == BookingStatus.PENDING_CONFIRMATION


def test_a_professor_who_declines_ends_the_request():
    meeting = group("S1", ["PROF1", "S2"])
    assert booking_service.decline_booking(who("PROF1"), meeting.booking_id, now=NOW).status == BookingStatus.CANCELLED
    assert ask("S3").status == BookingStatus.PENDING_CONFIRMATION


def test_the_organizer_cancels_instead_of_declining():
    with pytest.raises(booking_store.BookingStateError, match="cancel it"):
        booking_service.decline_booking(who("S1"), group("S1", ["S2"]).booking_id, now=NOW)


def test_a_student_cannot_move_a_time_the_professor_agreed_to():
    talk = ask("S1")
    assert move("S1", talk, 15).status == BookingStatus.PENDING_CONFIRMATION
    confirm("PROF1", talk)
    with pytest.raises(booking_store.BookingForbiddenError, match="send a new request"):
        move("S1", talk, 16)
    assert read(talk).start_at == "2030-05-08T09:30:00+00:00"
    assert move("PROF1", talk, 16).status == BookingStatus.RESCHEDULED


def test_an_agreement_does_not_carry_over_to_another_time():
    meeting = group("S2", ["PROF1", "PROF2"])
    confirm("PROF1", meeting)
    move("S2", meeting, 16)
    assert confirm("PROF2", meeting).status == BookingStatus.PENDING_CONFIRMATION
    assert confirm("PROF1", meeting).status == BookingStatus.CONFIRMED


def test_a_request_nobody_answered_frees_the_time(monkeypatch):
    first = ask("S1")
    with pytest.raises(booking_store.BookingConflictError):
        ask("S3")
    later = NOW + datetime.timedelta(days=3)
    monkeypatch.setattr(booking_store, "_now_utc", lambda: later)
    assert ask("S3", now=later).status == BookingStatus.PENDING_CONFIRMATION
    assert read(first).status == BookingStatus.EXPIRED


def test_the_periodic_check_closes_old_requests():
    ask("S1")
    assert booking_store.expire_due_bookings(NOW + datetime.timedelta(hours=47)) == 0
    assert booking_store.expire_due_bookings(NOW + datetime.timedelta(hours=49)) == 1
    assert booking_store.expire_due_bookings(NOW + datetime.timedelta(hours=49)) == 0


@pytest.fixture
def synced(monkeypatch):
    google = Google(monkeypatch)
    talk = confirm("PROF1", ask("S1"), sync_to_google=True)
    assert talk.google_event_id == "g1"
    return google, talk


@pytest.mark.parametrize("hour", [15, 14])
def test_both_times_are_held_while_a_booking_moves(synced, hour):
    google, talk = synced
    result = []

    def someone_else():
        try:
            result.append(ask("S3", hour))
        except booking_store.BookingConflictError:
            result.append("taken")
    google.during_patch = someone_else
    assert move("PROF1", talk, 15, sync_to_google=True).status == BookingStatus.RESCHEDULED
    assert result == ["taken"]


def stop_halfway(monkeypatch, step):
    """The server stops before the change is written down."""
    real = booking_store.finalize_booking_state
    monkeypatch.setattr(booking_store, "finalize_booking_state", lambda *a, **k: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        step()
    monkeypatch.setattr(booking_store, "finalize_booking_state", real)


LATER = NOW + datetime.timedelta(minutes=11)


def test_a_move_that_reached_google_is_finished(synced, monkeypatch):
    _, talk = synced
    stop_halfway(monkeypatch, lambda: move("PROF1", talk, 15, sync_to_google=True))
    assert read(talk).status == BookingStatus.CONFIRMING
    assert booking_service.recover_stuck_bookings(now=NOW + datetime.timedelta(minutes=5)) == 0
    assert booking_service.recover_stuck_bookings(now=LATER) == 1
    assert (read(talk).status, read(talk).start_at) == (BookingStatus.RESCHEDULED, "2030-05-08T09:30:00+00:00")


def test_a_move_that_did_not_reach_google_is_undone(synced, monkeypatch):
    google, talk = synced
    stop_halfway(monkeypatch, lambda: move("PROF1", talk, 15, sync_to_google=True))
    google.event |= {"start": at(14), "end": at(14)[:14] + "30:00+05:30"}
    assert booking_service.recover_stuck_bookings(now=LATER) == 1
    assert (read(talk).status, read(talk).start_at) == (BookingStatus.CONFIRMED, "2030-05-08T08:30:00+00:00")
    assert ask("S3", 15).status == BookingStatus.PENDING_CONFIRMATION
    with pytest.raises(booking_store.BookingConflictError):
        ask("S2", 14)


def test_google_out_of_reach_leaves_a_move_for_the_next_check(synced, monkeypatch):
    _, talk = synced
    stop_halfway(monkeypatch, lambda: move("PROF1", talk, 15, sync_to_google=True))

    def down(*a, **k):
        raise writer.CalendarWriteError("down")
    monkeypatch.setattr(writer, "verify_single_event", down)
    assert booking_service.recover_stuck_bookings(now=LATER) == 0
    assert booking_service.recover_stuck_bookings(now=NOW + datetime.timedelta(days=2)) == 1
    assert read(talk).status == BookingStatus.CONFIRMED


def test_a_confirmation_or_cancellation_that_stopped(synced, monkeypatch):
    google, talk = synced
    waiting = ask("S2", 17)
    stop_halfway(monkeypatch, lambda: confirm("PROF1", waiting))
    stop_halfway(monkeypatch, lambda: booking_service.cancel_booking(who("PROF1"), talk.booking_id, now=NOW))
    # Whoever acts next does not have to wait for the periodic check.
    done = booking_service.confirm_booking(who("PROF1"), waiting.booking_id, sync_to_google=False, now=LATER)
    assert done.status == BookingStatus.CONFIRMED
    assert booking_service.recover_stuck_bookings(now=LATER) == 1
    assert read(talk).status == BookingStatus.CANCELLED and google.event is None


def test_two_requests_for_one_slot_at_once():
    results = []

    def request(student):
        try:
            results.append(ask(student).status)
        except booking_store.BookingConflictError:
            results.append("taken")
    threads = [threading.Thread(target=request, args=(s,)) for s in ("S1", "S2", "S3")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(map(str, results)).count("taken") == 2


def test_goal_and_action_receipts_survive_replays():
    from pipeline.timetable import goal_store, plan_builder, task_store
    from pipeline.timetable.planning_schemas import (
        ActionPlan, ActionType, CalendarIntentType, PlannedAction, PlanStatus,
    )

    goal = goal_store.create_goal("S1", {"title": "Study", "target_minutes": 90})
    assert goal_store.update_goal(goal.goal_id, "S1", {"priority": 2}).target_minutes == 90
    kwargs = dict(goal_id=goal.goal_id, kind="progress", title="Study", body="Due soon",
                  idempotency_key=f"notice:{goal.goal_id}")
    assert goal_store.record_notification("S1", **kwargs)[0]
    assert not goal_store.record_notification("S1", **kwargs)[0]
    assert not goal_store.list_notifications("S2")

    action = PlannedAction(
        action_id="proposal", action_type=ActionType.PROPOSE_APPOINTMENT,
        tool_name="propose_appointment", description="Request office hours",
        input_params={"host_erp_id": "PROF1"}, expected_result="Booking created",
        changes_external_state=True, requires_confirmation=True, verification_method="booking_record_check",
    )
    plan = plan_builder._finalize_plan(ActionPlan(
        task_id="task-test", erp_id="S1", user_role="student",
        intent=CalendarIntentType.BOOK_APPOINTMENT, objective="Office hours",
        date_range_start="2030-05-08T14:00:00+05:30", date_range_end="2030-05-08T14:30:00+05:30",
        planned_actions=[action], confirmation_required=True, status=PlanStatus.WAITING_FOR_CONFIRMATION,
    ))
    task = task_store.create_task(plan, thread_id="test-thread")
    task_store.confirm_task_revision(task.task_id, "S1", expected_revision=1, expected_plan_hash=plan.plan_hash)
    task_store.claim_task_execution(task.task_id, "S1", expected_revision=1, expected_plan_hash=plan.plan_hash)
    receipt = dict(task_id=task.task_id, erp_id="S1", action_id=action.action_id, action_type=action.action_type.value)
    assert task_store.claim_action_receipt("receipt", **receipt)[0]
    assert not task_store.claim_action_receipt("receipt", **receipt)[0]


def test_detail_edits_update_google_and_notify(synced, monkeypatch):
    google, talk = synced
    notices = []
    monkeypatch.setattr(notification_coordinator, "notify_booking_participants",
                        lambda booking, **kw: notices.append(booking.revision))
    edited = booking_service.edit_booking(talk.booking_id, "S1", expected_revision=talk.revision,
                                          title="New topic", location="Lab 1")
    patch = google.calls[-1][1]
    assert (patch["summary"], patch["location"], patch["expected_etag"]) == ("New topic", "Lab 1", talk.google_etag)
    assert patch["send_updates"] == "all" and notices == [edited.revision]
    assert read(talk).verification_status == "verified"
    google.event = None
    with pytest.raises(booking_service.BookingExecutionError, match="Booking saved"):
        booking_service.edit_booking(talk.booking_id, "S1", title="Updated again")
    assert read(talk).verification_status == "failed"
