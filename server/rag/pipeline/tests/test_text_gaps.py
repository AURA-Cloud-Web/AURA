"""Typed and pasted text is tidied once, and reading it stays quick at the largest allowed size."""
import time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from api.schemas import ChatRequest
from pipeline.compound_detection import analyze_compound_query
from pipeline.memory.context_selection import SelectionRequest, select_context
from pipeline.memory.context_selection.reference_anchors import _LIST_ITEM
from pipeline.memory.history_window import history_messages
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from pipeline.timetable import agent
from pipeline.text_gaps import limit_gaps, tidy_question
from pipeline.understanding.node8_rewriting.resolver import _extract_candidates_from_text

LIMIT_SECONDS = 0.5


def timed(call, *args, **kwargs):
    start = time.perf_counter()
    result = call(*args, **kwargs)
    assert time.perf_counter() - start < LIMIT_SECONDS
    return result


def filled(before, after, gap=" ", size=2000):
    return before + gap * (size - len(before) - len(after)) + after


@pytest.mark.parametrize("raw,tidy", [
    ("  What is the   hostel fee?  ", "What is the hostel fee?"),
    ("Two parts:\r\n\r\n 1. fees\n\n\n2. dates", "Two parts:\n1. fees\n2. dates"),
    ("library \u200b \u200b \ufeff hours", "library hours"),
    ("ડીએયુની  ફી", "ડીએયુની ફી"),
    ("one two", "one two"),
])
def test_question_keeps_its_words_and_line_breaks(raw, tidy):
    assert ChatRequest(question=raw).question == tidy == tidy_question(raw)


def test_blank_question_is_refused():
    with pytest.raises(ValidationError):
        ChatRequest(question=" \n ")


def test_history_keeps_its_layout():
    layout = "Steps:\n\n1. One\n2. Two\n\n| a   | b |\n\n```\nif x:\n        return 1\n```\n"
    body = ChatRequest(question="q", history=[{"role": "assistant", "content": layout}], summary=layout)
    assert body.history[0].content == body.summary == layout
    assert limit_gaps("a" + "\n" * 500 + "b" + " " * 500 + "c") == "a\nb c"
    assert ChatRequest(question="q").summary is None


@pytest.mark.parametrize("question", [
    filled("syllabus of", "a;b"),
    filled("please", "tell me the hostel fee"),
    filled("", "What is the hostel fee?"),
    filled("who teaches", "a;b"),
    filled("syllabus of", "a;b", gap="\n"),
    ("the course file " * 125)[:1999] + ";",
])
def test_course_lookup_is_quick(question):
    lookup = SimpleNamespace(_course_overviews=lambda *a, **k: [])
    timed(RetrievalPipeline._course_file_evidence, lookup, question, ["public"], None)


@pytest.mark.parametrize("gap", ["\n", " ", " \n", "\t"])
def test_earlier_messages_are_read_quickly(gap):
    text = (gap * 20_000)[:20_000]
    turns = [{"role": "user", "content": "list them"}, {"role": "assistant", "content": text + "x"}]
    timed(select_context, SelectionRequest(query="tell me about the second one", history=tuple(turns)))
    timed(history_messages, turns)
    timed(_extract_candidates_from_text, text, source_turn_id="1", source_kind="selected_turn", turn_order=1)


@pytest.mark.parametrize("words", ["between a ", "between and ", "greater than and "])
def test_long_ranges_are_read_quickly(words):
    timed(analyze_compound_query, (words * 250)[:2000])


@pytest.mark.parametrize("text,items", [
    ("1. Fees\n2. Dates\n3. Forms", 3),
    ("Options: - one\n- two", 2),
    ("Here:\n\n  * one\n\n  * two", 2),
    ("no list here", 0),
])
def test_list_items_are_still_counted(text, items):
    assert len(_LIST_ITEM.findall(text)) == items


def test_list_items_are_still_offered_for_follow_ups():
    found = _extract_candidates_from_text(
        "Pick one:\n\n1.  Apply online\n  - Visit the office\n", source_turn_id="1",
        source_kind="selected_turn", turn_order=1)
    assert [item.value for item in found if item.entity_type == "LIST_ITEM"] == ["Apply online", "Visit the office"]


def test_answer_footer_is_still_removed():
    turns = [{"role": "user", "content": "fees?"},
             {"role": "assistant", "content": "It is 10.\n\n  Data period: 2026-27\nMore."}]
    assert "Data period" not in history_messages(turns)[-1]["content"]


@pytest.mark.parametrize("name,text,words", [
    ("_CALENDAR_CONFIRMATION_CONTEXT_RE", "Your Google Calendar is linked.\nReply go ahead", "google calendar "),
    ("_CALENDAR_UNSYNC_CONFIRMATION_CONTEXT_RE", "Clear the classes\nfrom your calendar?", "clear "),
    ("_TIMETABLE_EDIT_CONFIRMATION_CONTEXT_RE", "Save these changes\nto your timetable?", "lab "),
])
def test_confirmation_context_finds_both_words_in_any_order(name, text, words):
    pattern = getattr(agent, name)
    first, second = text.split("\n")
    assert pattern.search(text) and pattern.search(f"{second}\n{first}")
    assert not pattern.search(first) and not pattern.search(second)
    assert not timed(pattern.search, words * 5_000)
