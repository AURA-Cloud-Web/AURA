"""Load the configured term from the bundled registrar workbooks."""
from collections import Counter
import os
from uuid import NAMESPACE_URL, uuid5
from pathlib import Path
import re

from pipeline.timetable.xlsx_parser import parse_timetable
from scripts.import_timetable_xlsx import _import_to_db

WORKBOOK = Path(__file__).resolve().parents[3] / "data/time_table/Lecture_TT_Autumn2026-27_v9.xlsx"


def sync_winter(label):
    from psycopg2.extras import execute_values
    from db.connection import get_conn
    from pipeline.timetable.campus_schedule import winter_rows

    # Keep master IDs (and linked selections/overrides) on time, room or staff edits.
    occurrences = Counter()
    rows = winter_rows()
    fields = tuple(rows[0])
    values = []
    for row in rows:
        key = (label, row["program"], row["branch"], row["sem"], row["sec"], row["lab_group"],
               row["course_code"], row["session_type"], row["day_of_week"])
        occurrences[key] += 1
        uid = str(uuid5(NAMESPACE_URL, f"aura/timetable/{key}/{occurrences[key]}"))
        values.append((uid, label, True, *(row[field] for field in fields)))

    columns = ", ".join(fields)
    incoming = ", ".join(f"EXCLUDED.{field}" for field in fields)
    existing = ", ".join(f"timetable_master.{field}" for field in fields)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("LOCK TABLE timetable_master IN SHARE ROW EXCLUSIVE MODE")
        execute_values(cur, f"""
            INSERT INTO timetable_master (id, semester_label, workbook_managed, {columns}) VALUES %s
            ON CONFLICT (id) DO UPDATE SET semester_label = EXCLUDED.semester_label, ({columns}) = ({incoming}), updated_at = now()
            WHERE timetable_master.semester_label IS NULL OR ({existing}) IS DISTINCT FROM ({incoming})
        """, values, page_size=len(values))
        changed = cur.rowcount
        cur.execute("""UPDATE timetable_master SET semester_label = NULL WHERE semester_label = %s
                       AND workbook_managed AND NOT (id = ANY(%s::uuid[]))""",
                    (label, [row[0] for row in values]))
        changed += cur.rowcount
    return changed


def seed():
    label = os.getenv("CURRENT_SEMESTER_LABEL", "").strip()
    if label == "Winter 2026-27":
        return sync_winter(label)
    if not re.fullmatch(r"Autumn\s*2026(?:[-–](?:20)?27)?", label, re.I):
        return 0
    records = parse_timetable(WORKBOOK)
    if not records:
        raise ValueError("The bundled timetable contains no classes")
    return _import_to_db(records, label, os.environ["AUTH_DB_URL"], only_if_empty=True)


if __name__ == "__main__":
    print(f"Changed {seed()} timetable rows.")
