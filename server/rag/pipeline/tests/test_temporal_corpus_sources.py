"""Regression checks for the reviewed current/historical source boundaries."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "server/rag/pipeline/ingestion/chunking"))
from process_corpus import process_markdown_file, _mask_unreadable_ocr
from parser import extract_frontmatter


@pytest.fixture(autouse=True)
def offline_tokenizer(monkeypatch, whitespace_tokenizer):
    monkeypatch.setattr("chunker._get_tokenizer", lambda: whitespace_tokenizer)


def contents(relative):
    chunks = process_markdown_file(ROOT / "data" / relative)
    assert chunks
    assert all(chunk["authorization"] == ["public"] for chunk in chunks)
    assert len({chunk["chunk_id"] for chunk in chunks}) == len(chunks)
    return "\n".join(chunk["text"] for chunk in chunks)


def test_ugc_misleading_fee_rows_are_not_retrievable():
    path = ROOT / "data/administration/ugc/ugc_proforma_for_inspection_2025.md"
    meta, body = extract_frontmatter(path.read_text())
    filtered = _mask_unreadable_ocr(body)
    assert len(body.splitlines()) == len(filtered.splitlines())
    assert "65,000" in body
    assert "65,000" not in filtered
    assert "65,000" not in contents("administration/ugc/ugc_proforma_for_inspection_2025.md")


def test_current_btech_fee_scope_and_charge_separation():
    text = contents("policies/fees_and_aid/fee_structure.md")
    assert "1,92,500" in text
    assert "2,500 per semester" in text
    assert "2026 admission" in text
    assert "earlier admission cohort" in text
    assert "65,000" not in text
    assert "6,000 per semester" in text


def test_refund_and_attendance_are_not_universal_guessed_rules():
    refund = contents("policies/fees_and_aid/refund_withdrawal_policy.md")
    assert "formally notified last date of admission" in refund
    assert "31–90" not in refund and "80%" not in refund
    attendance = contents("policies/academic/attendance_policy.md")
    assert "at least 80%" in attendance
    assert "2021-22" in attendance
    assert "DX grade" not in attendance


def test_placement_old_summary_no_longer_supplies_current_staff():
    live = contents("placements/placement_cell.md")
    assert "Yash Agrawal" in live
    for path in ("placements/reports/iprs_report_2023_24.md", "placements/reports/iprs_report_2023_24_v2.md"):
        text = contents(path)
        assert "Hemant" not in text
        assert "2023-24" in text
        assert "official" in text.lower()
