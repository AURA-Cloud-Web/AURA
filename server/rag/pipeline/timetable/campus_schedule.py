"""Convert the registrar Winter grids into personal timetable master rows."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[4] / "data/time_table/winter_2026_27"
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


SEMESTERS = {"II": 2, "IV": 4, "VI": 6, "VIII": 8}
BRANCHES = {"CS": "ICT-CS", "CS only": "ICT-CS", "ICT and CS": "ICT/ICT-CS",
            "ICT and ICT-CS": "ICT/ICT-CS", "ICT Hons with minor in CS": "ICT-CS",
            "DS + AI": "DS-AI", "Institute Cores": ""}


def assignments(entry, cohort):
    day, start, end, kind, course, detail, room, staff = entry
    code, _, qualifier = course.partition(" (")
    qualifier = qualifier.rstrip(")")
    section = qualifier if qualifier in {"A", "B", "C", "D"} else ""
    group = ""
    if cohort == "Elective":
        # The lecture grid pools electives. The practical grid names eligible cohorts.
        yield "Elective", "", 0, "", "", code, "Elective"
        return

    program = cohort.split()[0]
    semesters = cohort.partition("Sem-")[2].partition(" ")[0] or "II"
    branch = cohort.partition("(")[2].partition(")")[0]
    if kind == "Lecture":
        if section:
            branch = "ICT/ICT-CS" if semesters == "IV" else ""
            if code == "EL203":
                branch = "ICT/ICT-CS/EVD"
        elif qualifier:
            branch = qualifier
        elif program == "BTech":
            # Cross-listed core, with a separate elective for EL464.
            if code != "ED322/EL464":
                raise ValueError(f"Unknown BTech core {course}")
            branch = "EVD"
            code = "ED322"
            yield "Elective", "", 0, "", "", "EL464", "Elective"
    elif re.fullmatch(r"[GT]\d+(?:/[GT]\d+)*", detail):
        group = detail
    elif detail:
        branch = detail
    branch = BRANCHES.get(branch, branch)
    category = "Elective" if "Minor" in cohort or "/" in semesters or semesters == "VIII" or (
        program == "MTech" and branch == "ICT") else "Core"
    if program == "MTech" and category == "Elective":
        branch = ""
    for roman in semesters.split("/"):
        yield program, branch, SEMESTERS[roman], section, group, code, category


def _course_titles(directory):
    """Read this term's slot tables once per import. Never guess between conflicting titles."""
    titles = {}
    for path in sorted(directory.glob("*.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.startswith("|"):
                continue
            cells = line.split("|")
            code = cells[1].strip()
            if len(cells) < 4 or not re.fullmatch(r"[A-Z]+[0-9]+", code):
                continue
            title = cells[2].strip().removesuffix(" (ICT only)")
            if title:
                titles.setdefault(code, set()).add(title)
    return {code: next(iter(names)) for code, names in titles.items() if len(names) == 1}


def winter_rows(root=ROOT):
    from .workbook import load_workbook

    lecture = load_workbook(root / "lectures.xlsx", data_only=True, keep_links=False)["Lecture Timetable"]
    lab = load_workbook(root / "labs_tutorials.xlsx", data_only=True, keep_links=False)["Winter 2027 Timetable"]
    if "Winter 2026-27" not in clean(lecture["A2"].value) or "Winter 2027" not in clean(lab["A2"].value):
        raise ValueError("Expected the Winter 2026-27 workbooks")
    titles = _course_titles(root.parents[1] / "academics/timetable/winter/2026-27")
    rows = []
    for entry, cohort in [*lectures(lecture), *practicals(lab)]:
        day, start, end, kind, _, _, room, staff = entry
        for program, branch, sem, section, group, code, category in assignments(entry, cohort):
            name = titles.get(code, code) if category == "Elective" else code
            rows.append(dict(year=sem // 2, sem=sem, sec=section, program=program, branch=branch,
                             lab_group=group, course_code=code, course_name=name, course_type=category,
                             session_type=kind.lower(), day_of_week=day, start_time=start, end_time=end,
                             room=room, faculty_name=staff, batch_raw=cohort))
    if {r["session_type"] for r in rows} != {"lecture", "lab", "tutorial"}:
        raise ValueError("Missing session type")
    return rows
