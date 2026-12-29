"""Validate the current dashboard sources and replacement behaviour without a database."""
from types import SimpleNamespace

from fastapi import HTTPException
from openpyxl import Workbook
import pytest

from api.routes.timetable_routes import get_campus_timetable
from pipeline.timetable import campus_schedule as campus


def test_deployed_workbooks_have_complete_timed_sessions():
    result = campus.campus_schedule()
    rows = result["sessions"]
    assert {row["kind"] for row in rows} == {"Lecture", "Tutorial", "Lab"}
    assert {row["day"] for row in rows} == set(range(5))
    assert all(row["start"] < row["end"] and row["cohorts"] and row["room"] for row in rows)
    for role in ("student", "faculty", "admin"):
        assert get_campus_timetable(SimpleNamespace(role=role)) is result
    with pytest.raises(HTTPException) as denial:
        get_campus_timetable(SimpleNamespace(role="guest"))
    assert denial.value.status_code == 403


def test_replacing_either_workbook_refreshes_shared_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(campus, "ROOT", tmp_path)
    lecture = Workbook()
    sheet = lecture.active
    sheet.title = "Lecture Timetable"
    sheet["A2"] = "Winter 2026-27"
    for i, day in enumerate(campus.DAYS):
        sheet.cell(4, 4 + i * 5, day)
    sheet.merge_cells("A6:A7")
    sheet["A6"] = "2:00 - 2:50 PM"
    sheet["C6"] = "BTech Sem-II"
    sheet.append([None, None, None, "IC109/110 (C)", "Slot-3", "AB", "CEP-101"])
    lecture.create_sheet("FacultyNameAbbreviations")["A3"] = "Example (AB)"
    lecture.worksheets[1]["B3"] = "AB"
    lecture.save(tmp_path / "lectures.xlsx")

    lab = Workbook()
    grid = lab.active
    grid.title = "Winter 2027 Timetable"
    grid["A2"] = "Lab/Tutorial Time-Table (Winter 2027)"
    for i, day in enumerate(campus.DAYS):
        grid.cell(5, i + 2, day)
    for group in ("ICT", "MnC"):
        grid.append([f"SEMESTER II: BTech ({group})"])
        grid.append(["17:00 to 19:00", "`", "G1/G2", None, None, None, "LAB001", "IT559", "AB"])
    grid.append(["11:00 - 12:00", None, None, "Tut. T3", None, None, "CEP-106", "IC111", "AB"])
    grid.append(["Free-slot", "EL415", None, None, None, None, None, None, "AB"])
    lab.save(tmp_path / "labs_tutorials.xlsx")
    result = campus.campus_schedule()
    assert len(result["sessions"]) == 3
    first, second, third = result["sessions"]
    assert (first["start"], first["end"], first["course"]) == ("14:00", "14:50", "IC109/IC110 (C)")
    assert first["faculty"] == "Example (AB)"
    assert second["day"] == 1 and second["detail"] == "G1/G2" and len(second["cohorts"]) == 2
    assert third["detail"] == "T3" and "EL415" in result["notes"][0]

    sheet["G7"] = "NEW-ROOM"
    lecture.save(tmp_path / "lectures.xlsx")
    assert campus.campus_schedule()["sessions"][0]["room"] == "NEW-ROOM"
    grid["G10"] = "NEW-TUTORIAL"
    lab.save(tmp_path / "labs_tutorials.xlsx")
    assert campus.campus_schedule()["sessions"][2]["room"] == "NEW-TUTORIAL"

    (tmp_path / "lectures.xlsx").unlink()
    with pytest.raises(HTTPException) as error:
        get_campus_timetable(SimpleNamespace(role="student"))
    assert error.value.status_code == 503
