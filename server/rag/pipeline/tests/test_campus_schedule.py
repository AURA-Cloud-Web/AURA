"""The registrar grids should drive the existing personal timetable."""
from pipeline.timetable.campus_schedule import winter_rows


def test_winter_sources():
    rows = winter_rows()
    assert {row["session_type"] for row in rows} == {"lecture", "lab", "tutorial"}
    assert {row["day_of_week"] for row in rows} == set(range(5))
    assert all(row["start_time"] < row["end_time"] and row["room"] for row in rows)
    assert all(len(row["lab_group"]) <= 10 for row in rows)
    assert any(row["course_code"] == "IC108" and row["lab_group"] == "G1/G2" for row in rows)
    assert any(row["course_code"] == "IC111" and row["lab_group"] == "T3" for row in rows)
