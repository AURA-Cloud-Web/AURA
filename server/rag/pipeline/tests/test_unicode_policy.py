import pytest

from pipeline.input_processing.schemas import InputValidationError
from pipeline.input_processing.unicode_policy import build_text_views
from pipeline.input_processing.offset_mapper import raw_span


def test_nfc_and_casefold_detection_keep_raw_offsets():
    raw = "Cafe\u0301  IT-314"
    model, match, offsets, log, scripts = build_text_views(raw)
    assert model == "Café  IT-314"
    assert match == "café it-314"
    assert "NFC_at_3" in log
    start, end = raw_span(offsets, model.index("IT-314"), model.index("IT-314") + 6)
    assert raw[start:end] == "IT-314"
    assert "LATIN" in scripts


@pytest.mark.parametrize("bidi", ["\u202e", "\u2066", "\u200f"])
def test_bidirectional_controls_are_rejected(bidi):
    with pytest.raises(InputValidationError):
        build_text_views(f"show {bidi}my schedule")


def test_zero_width_space_is_removed_only_from_derived_view():
    raw = "DAU\u200b timetable"
    model, match, _offsets, log, _scripts = build_text_views(raw)
    assert model == "DAU timetable"
    assert match == "dau timetable"
    assert raw == "DAU\u200b timetable"
    assert any(item.startswith("removed_default_ignorable") for item in log)
