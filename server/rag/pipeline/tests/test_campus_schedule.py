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


def test_winter_elective_names_cover_lectures_and_labs():
    electives = [row for row in winter_rows() if row["course_type"] == "Elective"]
    assert electives and all(row["course_name"] != row["course_code"] for row in electives)
    assert {(row["session_type"], row["course_name"]) for row in electives
            if row["course_code"] == "IT559"} == {
        ("lecture", "Distributed Systems"), ("lab", "Distributed Systems"),
    }


def test_conflicting_slot_titles_fall_back_to_code(tmp_path):
    from pipeline.timetable.campus_schedule import _course_titles

    (tmp_path / "Slot_1.md").write_text(
        "| AB123 | One | Elective |\n| AB123 | Two | Elective |\n"
        "| AB124 | Networks | Elective |\n| AB124 | Networks (ICT only) | Elective |\n"
    )
    assert _course_titles(tmp_path) == {"AB124": "Networks"}
