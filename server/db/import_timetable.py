"""Import one semester's official timetable CSV.

Required columns: year, sem, sec, day, start_time, end_time, course_code,
course_name. Leave sec blank for classes shared by all sections. Optional
columns: session_type (default lecture), room, faculty_name, program, branch,
course_type, lab_group.

    python server/db/import_timetable.py timetable.csv --semester "Autumn 2026"

CURRENT_SEMESTER_LABEL supplies the default semester. An exact re-import skips
existing slots. --replace-cohort explicitly replaces the listed year, semester,
section, programme and branch combinations within the selected term, in one
transaction. A class keeps its id when its time, room or teacher changes, so
students keep their electives and changes. Classes that students chose and that
are missing from the file are deleted only with --force. Blank programme or branch values match only unlabelled rows.
"""
import argparse
import csv
from datetime import time
import os
from pathlib import Path
import sys

from psycopg2 import sql

server = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(server), str(server / "rag")]
from db.connection import get_conn
from db.timetable_rows import replace_rows
from pipeline.timetable.service import parse_day, TimetableError, VALID_SESSION_TYPES

_REQUIRED = ("year", "sem", "sec", "day", "start_time", "end_time", "course_code", "course_name")
_OPTIONAL = ("room", "faculty_name", "program", "branch", "course_type", "lab_group")
_COLUMNS = (*_REQUIRED[:3], "day_of_week", *_REQUIRED[4:], "session_type", *_OPTIONAL, "semester_label")


def _slot(row, semester):
    year, sem = int(row["year"]), int(row["sem"])
    start, end = time.fromisoformat(row["start_time"]), time.fromisoformat(row["end_time"])
    session = (row.get("session_type") or "lecture").lower()
    if min(year, sem) < 1 or start >= end or not row["course_code"] or not row["course_name"]:
        raise ValueError("expected a positive cohort, increasing times, course code and name")
    if session not in VALID_SESSION_TYPES:
        raise ValueError("unknown session_type")
    return (year, sem, row["sec"].upper(), parse_day(row["day"]), start, end,
            row["course_code"], row["course_name"], session,
            *(row.get(key) or None for key in _OPTIONAL), semester)


def import_csv(path: str, replace_cohort: bool = False, semester: str | None = None, force: bool = False) -> int:
    semester = (semester or os.getenv("CURRENT_SEMESTER_LABEL") or "").strip() or None
    slots = []
    with open(path, newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        missing = set(_REQUIRED).difference(reader.fieldnames or ())
        if missing:
            raise ValueError("Missing timetable columns: " + ", ".join(sorted(missing)))
        for row in reader:
            try:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError("unexpected number of columns")
                slots.append(_slot({k: v.strip() for k, v in row.items()}, semester))
            except (ValueError, TimetableError) as exc:
                raise ValueError(f"Timetable row {reader.line_num}: {exc}") from exc

    if not slots:
        return 0
    columns = sql.SQL(", ").join(map(sql.Identifier, _COLUMNS))
    placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in _COLUMNS)
    insert = sql.SQL("""
        INSERT INTO timetable_master ({cols})
        SELECT {args} WHERE NOT EXISTS (
            SELECT 1 FROM timetable_master WHERE ({cols}) IS NOT DISTINCT FROM ({args})
        )
    """).format(cols=columns, args=placeholders)
    inserted = 0
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("LOCK TABLE timetable_master IN SHARE ROW EXCLUSIVE MODE")
        if replace_cohort:
            cohort_indexes = [_COLUMNS.index(name) for name in ("year", "sem", "sec", "program", "branch")]
            for cohort in {tuple(slot[index] for index in cohort_indexes) for slot in slots}:
                inserted += replace_rows(cur, sql.SQL("""
                    year=%s AND sem=%s AND sec=%s
                    AND program IS NOT DISTINCT FROM %s AND branch IS NOT DISTINCT FROM %s
                    AND semester_label IS NOT DISTINCT FROM %s
                """), (*cohort, semester), [
                    dict(zip(_COLUMNS, slot)) for slot in slots
                    if tuple(slot[index] for index in cohort_indexes) == cohort
                ], force=force)[0]
            return inserted
        for slot in slots:
            cur.execute(insert, slot + slot)
            inserted += cur.rowcount
    return inserted


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("csv_path")
    parser.add_argument("--replace-cohort", action="store_true")
    parser.add_argument("--force", action="store_true",
                        help="with --replace-cohort: also delete classes that students chose or changed")
    parser.add_argument("--semester", help="Semester label used by AURA's timetable queries")
    args = parser.parse_args()
    try:
        count = import_csv(args.csv_path, args.replace_cohort, args.semester, args.force)
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    print(f"Imported {count} timetable slots.")
