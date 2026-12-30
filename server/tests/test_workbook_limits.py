from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from pipeline.timetable import workbook


@pytest.mark.parametrize("limit,value", [("MAX_FILE", 30), ("MAX_ENTRIES", 1), ("MAX_EXPANDED", 1500)])
def test_workbook_limits_apply_before_xml_parsing(tmp_path, monkeypatch, limit, value):
    pytest.importorskip("openpyxl")
    path = tmp_path / "sample.xlsx"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name in ("a", "b"):
            archive.writestr(name, b"x" * 1000)
    monkeypatch.setattr(workbook, limit, value)
    with pytest.raises(ValueError, match="exceeds"):
        workbook.load_workbook(path)
