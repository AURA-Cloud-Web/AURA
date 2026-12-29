"""Read the shared campus schedule independently of personal calendar data."""
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import re
from threading import Lock

ROOT = Path(__file__).resolve().parents[4] / "data/time_table/winter_2026_27"
_LOCK = Lock()
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]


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
    ends = {block.min_row: block.max_row for block in sheet.merged_cells.ranges
            if block.min_col == block.max_col == 1}
    for first in range(6, sheet.max_row + 1):
        label = clean(sheet.cell(first, 1).value)
        if first not in ends and not re.match(r"^\d{1,2}:", label):
            continue
        start, end = times(label)
        cohort = ""
        for row in range(first, ends.get(first, first) + 1):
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


def notes(lecture, lab):
    """Preserve untimed workbook entries without manufacturing calendar events."""
    result = []
    for row in lecture.values:
        if clean(row[8]).lower() == "certificate course":
            result.append(f"{clean(row[4])} · {clean(row[8])} · {clean(row[11])} · "
                          f"{clean(row[9])} {clean(row[10])}")
    for row in lab.values:
        if clean(row[0]) == "Free-slot":
            result.append(f"{clean(row[1])} · Lab free slot · {clean(row[8])}")
    return result


def campus_schedule():
    # The deployed files are shared by all users. Re-parse only on replacement.
    with _LOCK:
        files = (ROOT / "lectures.xlsx", ROOT / "labs_tutorials.xlsx")
        versions = []
        for path in files:
            stat = path.stat()
            versions.append((path, stat.st_mtime_ns, stat.st_size, stat.st_ino))
        return _read(tuple(versions))


@lru_cache(maxsize=1)
def _read(sources):
    from openpyxl import load_workbook

    book, labs = (load_workbook(path, data_only=True, keep_links=False) for path, *_ in sources)
    lecture = book["Lecture Timetable"]
    lab = labs["Winter 2027 Timetable"]
    if "Winter 2026-27" not in clean(lecture["A2"].value) or "Winter 2027" not in clean(lab["A2"].value):
        raise ValueError("Expected the Winter 2026-27 workbooks")
    groups = defaultdict(set)
    for entry, cohort in lectures(lecture):
        groups[entry].add(cohort)
    for entry, cohort in practicals(lab):
        groups[entry].add(cohort)
    names = {clean(code): re.sub(r"\s*\([^()]+\)$", "", clean(name))
             for name, code in book["FacultyNameAbbreviations"].iter_rows(min_row=3, max_col=2, values_only=True)
             if name and code}
    records = []
    for entry, cohorts in sorted(groups.items()):
        day, start, end, kind, course, detail, room, staff = entry
        faculty = ", ".join(f"{names[c]} ({c})" if c in names else c for c in staff.split("/"))
        records.append(dict(day=day, start=start, end=end, kind=kind, course=course,
                            detail=detail, room=room, faculty=faculty, cohorts=sorted(cohorts)))
    if {r["kind"] for r in records} != {"Lecture", "Lab", "Tutorial"}:
        raise ValueError("Missing session type")
    return {"sessions": records, "notes": notes(lecture, lab)}
