"""Build the read-only Winter 2026–27 dashboard from the DAU lecture and practical grids.

python scripts/build_dashboard_timetable.py Lecture.xlsx Lab-Tutorial.xlsx
Requires openpyxl. Only scheduled classes and referenced faculty are exported.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

from openpyxl import load_workbook

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
OUTPUT = Path(__file__).resolve().parents[1] / "aura/app/dashboard/timetable/winter.json"


def clean(value):
    return " ".join(str(value or "").split())


def times(label):
    match = re.fullmatch(r"(\d{1,2}):(\d\d)\s*(?:-|to)\s*(\d{1,2}):(\d\d)\s*(PM)?", label)
    if not match:
        raise ValueError(f"Unrecognized time {label!r}")
    h, m, end_h, end_m = map(int, match.groups()[:4])
    if match[5]:
        h, end_h = h % 12 + 12, end_h % 12 + 12
    if not (0 <= h <= end_h < 24 and max(m, end_m) < 60 and (h, m) < (end_h, end_m)):
        raise ValueError(f"Invalid time {label!r}")
    return f"{h:02}:{m:02}", f"{end_h:02}:{end_m:02}"


def lectures(sheet):
    columns = range(4, 25, 5)
    if [clean(sheet.cell(4, col).value) for col in columns] != DAYS:
        raise ValueError("Unexpected lecture grid")
    # Read only the time blocks. The sheet repeats headers and ends with untimed notes.
    for block in sheet.merged_cells.ranges:
        if block.min_col != 1 or block.max_col != 1:
            continue
        start, end = times(clean(sheet.cell(block.min_row, 1).value))
        cohort = ""
        for row in range(block.min_row, block.max_row + 1):
            cohort = clean(sheet.cell(row, 3).value) or cohort
            for day, col in enumerate(columns):
                course, slot, staff, room = (clean(sheet.cell(row, col + i).value) for i in range(4))
                if course.startswith("NO LECTURES") or not any((course, slot, staff, room)):
                    continue
                if not all((course, cohort, room, staff, slot)):
                    raise ValueError(f"Incomplete lecture at {sheet.cell(row, col).coordinate}")
                course = re.sub(r"^([A-Z]+)(\d+)/(\d+)\b", r"\1\2/\1\3", course)
                yield (day, start, end, "Lecture", course, slot, room, staff), cohort


def practicals(sheet):
    if [clean(sheet.cell(5, col).value) for col in range(2, 7)] != DAYS:
        raise ValueError("Unexpected practical grid")
    cohort = ""
    for row in sheet.iter_rows(min_row=6, values_only=True):
        label, *days, room, course, staff = map(clean, row[:9])
        if label.startswith("SEMESTER"):
            semester, programme = label.split(":", 1)
            semester = semester.removeprefix("SEMESTER").strip(" -")
            programme = programme.strip().replace("B Tech", "BTech").replace("Mtech", "MTech")
            cohort = f"{programme} Sem-{semester}"
            continue
        if not any(days) or label == "Free-slot":
            continue
        start, end = times(label)
        for day, value in enumerate(days):
            if value in ("", "`"):  # stray marks on the IT559 rows
                continue
            if not all((course, room, staff, cohort)):
                raise ValueError(f"Incomplete practical for {value}")
            tutorial = value.startswith("Tut.")
            group = value.removeprefix("Tut.").strip()
            if group == course:
                group = ""
            elif group.startswith(course + " "):
                group = group[len(course):].strip(" ()")
            yield (day, start, end, "Tutorial" if tutorial else "Lab", course, group,
                   room, re.sub(r"\s*/\s*", "/", staff)), cohort


def build(lecture_path, lab_path):
    book = load_workbook(lecture_path, data_only=True)
    labs = load_workbook(lab_path, data_only=True)
    if "Winter 2026-27" not in clean(book["Lecture Timetable"]["A2"].value) or "Winter 2027" not in clean(labs.active["A2"].value):
        raise ValueError("Expected the Winter 2026-27 workbooks")
    groups = defaultdict(set)
    for entry, cohort in lectures(book["Lecture Timetable"]):
        groups[entry].add(cohort)
    for entry, cohort in practicals(labs.active):
        groups[entry].add(cohort)
    names = {clean(code): re.sub(r"\s*\([^()]+\)$", "", clean(name))
             for name, code in book["FacultyNameAbbreviations"].iter_rows(min_row=3, values_only=True)}
    records = []
    for entry, cohorts in sorted(groups.items()):
        day, start, end, kind, course, detail, room, staff = entry
        faculty = ", ".join(f"{names[c]} ({c})" if c in names else c for c in staff.split("/"))
        records.append(dict(day=day, start=start, end=end, kind=kind, course=course,
                            detail=detail, room=room, faculty=faculty, cohorts=sorted(cohorts)))
    if {r["kind"] for r in records} != {"Lecture", "Lab", "Tutorial"}:
        raise ValueError("Missing session type")
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lectures")
    parser.add_argument("practicals")
    args = parser.parse_args()
    rows = build(args.lectures, args.practicals)
    OUTPUT.write_text("[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n")
