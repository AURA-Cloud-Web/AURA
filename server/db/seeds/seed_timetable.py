"""Populate an empty lecture schedule only for the term of the bundled workbook."""
import os
from pathlib import Path
import re

from pipeline.timetable.xlsx_parser import parse_timetable
from scripts.import_timetable_xlsx import _import_to_db

WORKBOOK = Path(__file__).resolve().parents[3] / "data/time_table/Lecture_TT_Autumn2026-27_v9.xlsx"


def seed():
    label = os.getenv("CURRENT_SEMESTER_LABEL", "").strip()
    if not re.fullmatch(r"Autumn\s*2026(?:[-–](?:20)?27)?", label, re.I):
        return 0
    records = parse_timetable(WORKBOOK)
    if not records:
        raise ValueError("The bundled timetable contains no classes")
    return _import_to_db(records, label, os.environ["AUTH_DB_URL"], only_if_empty=True)


if __name__ == "__main__":
    print(f"Added {seed()} timetable rows.")
