"""Classes imported with only a code get their name from the course catalogue."""
import pytest

from pipeline.timetable import service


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
