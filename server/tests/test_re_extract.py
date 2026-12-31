"""The script that repairs a source page never makes it shorter or writes an error into it."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/re-extract.py"


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("re_extract", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_long_page_is_cleaned_to_its_end(script, monkeypatch):
    page = "\n".join(f"Rule {n}: " + "text " * 20 for n in range(600))
    sent = []
    monkeypatch.setattr(script, "_clean_piece", lambda piece, *_: sent.append(piece) or piece)
    assert script.llm_cleanup(page, "t", "u").count("Rule ") == 600
    assert "".join(sent) == page and max(map(len, sent)) <= script.LLM_WINDOW
    assert all(piece.startswith("Rule ") for piece in sent)


def test_a_part_that_comes_back_too_short_stays_as_it_was(script, monkeypatch):
    monkeypatch.setattr(script, "_clean_piece", lambda *_: "Summary.")
    page = "A rule that matters. " * 100
    assert script.llm_cleanup(page, "t", "u") == page.strip()


@pytest.mark.parametrize("name", ["extract_excel", "extract_docx"])
def test_a_file_that_cannot_be_read_stops_the_repair(script, name):
    with pytest.raises(script.ExtractionFailedError):
        getattr(script, name)(b"not a document")


def test_downloads_check_the_certificate(script, monkeypatch):
    seen = {}

    class Requests:
        @staticmethod
        def get(url, **options):
            seen.update(options)
            raise OSError("stop")

    monkeypatch.setattr(script, "requests", Requests)
    assert script.download("https://example.org") is None
    assert seen.get("verify", True) is True and "verify=False" not in SCRIPT.read_text(encoding="utf-8")
