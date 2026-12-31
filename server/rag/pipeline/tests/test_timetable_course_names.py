"""Classes imported with only a code get their name from the course catalogue."""
import datetime

import pytest

from pipeline.google_calendar import writer
from pipeline.timetable import notifier, service


def slot(code, name):
    return {"id": code, "course_code": code, "course_name": name}


def test_only_classes_without_a_name_are_looked_up(monkeypatch):
    asked = []

    def query(sql, params):
        asked.append(params[0])
        return [{"code": "SC407", "title": "Environmental Science"}]
    monkeypatch.setattr(service.db_conn, "query", query)
    week = {"cohort": {"year": 4}, "timetable": [slot("SC407", "SC407"), slot("IT590", "Statistical Tools"),
                                                 slot("XX999", "XX999"), slot("", "Club meeting"), slot("SC 407", None), slot("SC407", "My own name")]}
    named = service.with_course_names(week)
    assert [s["course_name"] for s in named["timetable"]] == [
        "Environmental Science", "Statistical Tools", "XX999", "Club meeting", "Environmental Science", "My own name"]
    assert asked == [["SC407", "SC407", "XX999"]] and named["cohort"] == {"year": 4}
    assert week["timetable"][0]["course_name"] == "SC407"


def test_no_lookup_when_every_class_has_a_name(monkeypatch):
    monkeypatch.setattr(service.db_conn, "query", lambda *a: pytest.fail("not needed"))
    week = {"timetable": [slot("IT590", "Statistical Tools")]}
    assert service.with_course_names(week) is week
    assert service.with_course_names({"timetable": []}) == {"timetable": []}


def test_the_timetable_still_loads_when_the_lookup_fails(monkeypatch):
    def down(*_):
        raise RuntimeError("no database")
    monkeypatch.setattr(service.db_conn, "query", down)
    week = {"timetable": [slot("SC407", "SC407")]}
    assert service.with_course_names(week) == week


def test_the_catalogue_knows_a_course_the_spreadsheet_left_unnamed():
    from db.seeds.seed_campus_entities import catalogue
    assert catalogue()["course:SC407"][2] == "Environmental Science"


@pytest.mark.parametrize("name, code, title", [
    ("Environmental Science", "SC407", "Environmental Science (SC407)"),
    ("SC407", "SC407", "SC407"),
    (None, "SC407", "SC407"),
    ("Club meeting", None, "Club meeting"),
])
def test_a_class_title_never_repeats_or_shows_a_missing_part(name, code, title):
    assert service.class_title({"course_name": name, "course_code": code}) == title


def test_a_reminder_has_the_name_the_code_and_the_room(monkeypatch):
    lookups, sent = [], []
    monkeypatch.setattr(service.db_conn, "query", lambda sql, params: lookups.append(params) or [
        {"code": "SC407", "title": "Environmental Science"}])
    monkeypatch.setattr(notifier.feature_switches, "is_on", lambda name: True)
    monkeypatch.setattr(notifier, "_send_exam_reminders", lambda now: 0)
    monkeypatch.setattr(notifier, "_subscriptions_by_erp", lambda: {"S1": [{"id": 1}], "S2": [{"id": 2}]})
    monkeypatch.setattr(notifier, "_class_batch", lambda erp_ids, now: (True, None))
    lecture = {**slot("SC407", "SC407"), "session_type": "lecture", "start_time": "09:00", "room": "LT-02"}
    monkeypatch.setattr(service, "find_slots_starting_in", lambda *a, **kw: [lecture])
    monkeypatch.setattr(notifier, "_notify_once", lambda erp_id, subs, day, start, code, title, body, **_: sent.append((erp_id, code, body)) or 1)
    assert notifier.run_scheduler_tick(datetime.datetime(2026, 9, 21, 8, 50, tzinfo=service._IST)) == 2
    body = "Environmental Science (SC407) at 09:00 · LT-02"
    assert sent == [("S1", "SC407", body), ("S2", "SC407", body)]
    assert len(lookups) == 1


def test_a_google_calendar_event_has_the_name_the_code_and_the_room(monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2026-12-01")
    event = writer._event_body(
        {**slot("SC407", "Environmental Science"), "session_type": "lecture", "day_of_week": 0,
         "start_time": "09:00", "end_time": "09:50", "room": "LT-02"},
        tz="Asia/Kolkata", reminders=[10], holidays=[], cal_id="primary", erp_id="202401001")
    assert event["summary"] == "Environmental Science (SC407)" and event["location"] == "LT-02"
