"""Load the configured term from the bundled registrar workbooks."""
import os
from pathlib import Path
import re

from pipeline.timetable.xlsx_parser import parse_timetable
from scripts.import_timetable_xlsx import _import_to_db

WORKBOOK = Path(__file__).resolve().parents[3] / "data/time_table/Lecture_TT_Autumn2026-27_v9.xlsx"


def sync_winter(label):
    from psycopg2 import sql
    from db.connection import get_conn
    from db.timetable_rows import replace_rows
    from pipeline.timetable.campus_schedule import winter_rows

    rows = [{**row, "semester_label": label, "workbook_managed": True} for row in winter_rows()]
    with get_conn() as conn, conn.cursor() as cur:
        return sum(replace_rows(cur, sql.SQL("semester_label = %s AND workbook_managed"), (label,), rows, retire=True))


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
