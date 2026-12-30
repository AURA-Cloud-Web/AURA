"""Bound timetable workbook expansion before parsing any spreadsheet XML."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

MAX_FILE = 8 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
MAX_ENTRIES = 512


def load_workbook(path, **options):
    from openpyxl import load_workbook as parse

    # Parse exactly the bytes checked, even if a new timetable replaces the file.
    with open(path, "rb") as source:
        data = source.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError("Timetable workbook exceeds file size limit")
    stream = BytesIO(data)
    with ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ENTRIES or sum(e.file_size for e in entries) > MAX_EXPANDED:
            raise ValueError("Timetable workbook exceeds expansion limits")
        remaining = MAX_EXPANDED
        for entry in entries:
            if entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or entry.flag_bits & 1:
                raise ValueError("Unsupported timetable archive format")
            with archive.open(entry) as member:
                while chunk := member.read(min(65536, remaining + 1)):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("Timetable workbook exceeds expansion limits")
    stream.seek(0)
    return parse(stream, **options)
