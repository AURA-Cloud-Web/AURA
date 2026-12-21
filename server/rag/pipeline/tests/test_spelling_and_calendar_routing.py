"""Misspelled campus questions reach the same routes as correctly spelled ones.

Covers three defects seen on "acadmic calender" and "academic calendar":

1. Deterministic checks matched exact words only, so a misspelled question
   skipped the academic calendar plan and the public routing rules.
2. Any mention of "calendar" counted as a Google Calendar sync request, which
   sent "academic calendar" to the personal lane.
3. Query traces showed 0 ms for every stage because the trace writer read the
   stage timings from a thread that has none.
"""

from __future__ import annotations

import contextvars
import math
import sys
import threading
import types
from pathlib import Path

RAG_DIR = Path(__file__).resolve().parents[2]
SERVER_DIR = RAG_DIR.parent
for _p in (str(SERVER_DIR), str(RAG_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest

from pipeline import query_logger
from pipeline.aura_chat_graph import AuraChatGraph, _is_calendar_sync_intent
from pipeline.input_processing import spelling
from pipeline.input_processing.spelling import corpus_vocabulary, correct_spelling
from pipeline.latency_tracker import init_tracker, reset_tracker
from pipeline.prechecks.calendar_precheck import is_public_calendar_document

CORPUS_SIZE = 1000


def _idf(document_frequency: int) -> float:
    return math.log(CORPUS_SIZE - document_frequency + 0.5) - math.log(document_frequency + 0.5)


# Common words get a low idf; "calendr" stands for a rare corpus typo.
VOCABULARY = {
    word: _idf(frequency)
    for word, frequency in {
        "academic": 400, "calendar": 120, "schedule": 90, "semester": 300, "hostel": 80,
        "hostile": 6, "library": 60, "timetable": 70, "attendance": 50, "exam": 200,
        "give": 100, "me": 300, "the": 900, "of": 900, "rules": 150, "is": 900, "who": 200,
        "khare": 12, "manish": 15, "faculty": 200, "course": 400, "courses": 300,
        "calendr": 1, "office": 100, "for": 900, "autumn": 100, "and": 900,
    }.items()
}


def fix(text: str) -> str:
    return correct_spelling(text, VOCABULARY, CORPUS_SIZE)


@pytest.mark.parametrize("query, expected", [
    ("acadmic calender", "academic calendar"),
    ("give me acadmic calender", "give me academic calendar"),
    ("exam shedule for autumn semister", "exam schedule for autumn semester"),
    ("libary", "library"),
    ("Acadmic Calender", "Academic Calendar"),
    ("ACADMIC calender", "ACADMIC calendar"),  # an acronym-shaped word is left alone
    ("timetble", "timetable"),
])
def test_corrects_one_edit_typos_to_common_corpus_words(query, expected):
    assert fix(query) == expected


def test_prefers_a_clearly_more_common_word():
    # "hostle" is one edit from both "hostel" and the rare "hostile".
    assert fix("hostle rules") == "hostel rules"


@pytest.mark.parametrize("query", [
    "Give me academic calendar",
    "who is Manish Khre",            # a capitalised name inside a sentence
    "who is Mehtaa",
    "who is meet virugama",          # names absent from the corpus
    "mid sem kab hai batao",         # Hinglish
    "IT314 syllabus",                # course codes
    "mail abc.calender@dau.ac.in",   # addresses
    "open https://example.org/acadmic/calender",
    "is the projector faulty",       # real word one edit from "faculty"
    "acad cal",                      # too short to correct safely
])
def test_leaves_names_codes_and_real_words_unchanged(query):
    assert fix(query) == query


def test_never_offers_a_rare_corpus_word_as_a_correction():
    # "calendrx" is one edit from "calendr" (df 1) and two from "calendar".
    assert fix("calendrx") == "calendrx"


def test_known_misspellings_need_no_vocabulary():
    assert correct_spelling("academic calander", None, 0) == "academic calendar"
    assert correct_spelling("exam schedual", None, 0) == "exam schedule"
    # One-edit typos need the corpus; without it the question is unchanged.
    assert correct_spelling("acadmic calender", None, 0) == "acadmic calender"


def test_corpus_vocabulary_reads_the_bm25_index():
    okapi = types.SimpleNamespace(idf=VOCABULARY, corpus_size=CORPUS_SIZE)
    pipeline = types.SimpleNamespace(retriever=types.SimpleNamespace(bm25=types.SimpleNamespace(bm25=okapi, chunks=[])))
    assert corpus_vocabulary(pipeline) == (VOCABULARY, CORPUS_SIZE)
    assert corpus_vocabulary(None) == (None, 0)
    assert corpus_vocabulary(types.SimpleNamespace(retriever=None)) == (None, 0)


def test_graph_corrects_with_its_pipeline_and_survives_errors(monkeypatch):
    okapi = types.SimpleNamespace(idf=VOCABULARY, corpus_size=CORPUS_SIZE)
    graph = types.SimpleNamespace(pipeline=types.SimpleNamespace(
        retriever=types.SimpleNamespace(bm25=types.SimpleNamespace(bm25=okapi, chunks=[]))))
    assert AuraChatGraph._correct_spelling(graph, "acadmic calender") == "academic calendar"

    def boom(*_args, **_kwargs):
        raise RuntimeError("index unavailable")

    monkeypatch.setattr(spelling, "correct_spelling", boom)
    assert AuraChatGraph._correct_spelling(graph, "acadmic calender") == "acadmic calender"


@pytest.mark.parametrize("query", [
    "academic calendar",
    "Academic calendar",
    "Give me academic calendar",
    "academic calendar 2026-27",
    "what is in the academic calendar",
    "when does autumn semester start as per academic calendar",
    "dau calendar",
    "holiday calendar",
])
def test_university_calendar_is_a_public_document_not_a_sync(query):
    assert is_public_calendar_document(query)
    assert not _is_calendar_sync_intent(query)
    assert not AuraChatGraph._has_personal_action_signal(query, [])


@pytest.mark.parametrize("query", [
    "sync my timetable to google calendar",
    "add academic calendar to my google calendar",
    "export the academic calendar to my calendar",
    "put exam dates from the academic calendar in my google calendar",
    "show my calendar",
    "add my classes to calendar",
])
def test_personal_and_write_calendar_requests_still_sync(query):
    assert not is_public_calendar_document(query)
    assert _is_calendar_sync_intent(query)


class _ThreadWithoutRequestContext:
    """Run the trace worker at once, in an empty context like a new thread."""

    def __init__(self, target=None, daemon=None):
        self._target = target

    def start(self):
        contextvars.Context().run(self._target)


@pytest.fixture
def recorded_trace(monkeypatch):
    recorded = {}
    monkeypatch.setattr(query_logger, "record_query_trace_sync", lambda **kwargs: recorded.update(kwargs))
    monkeypatch.setattr(threading, "Thread", _ThreadWithoutRequestContext)
    return recorded


def test_async_trace_keeps_the_request_stage_timings(recorded_trace):
    data, token = init_tracker()
    try:
        data["guardrail_time"] = 0.25
        data["retrieval_time"] = 1.5
        data["generation_time"] = 3.0
        query_logger.record_query_trace_async(query_text="academic calendar", user_role="student")
    finally:
        reset_tracker(token)
    assert recorded_trace["latency_guardrail_ms"] == 250
    assert recorded_trace["latency_retrieval_ms"] == 1500
    assert recorded_trace["latency_generation_ms"] == 3000


def test_async_trace_keeps_explicit_timings(recorded_trace):
    data, token = init_tracker()
    try:
        data["retrieval_time"] = 9.0
        query_logger.record_query_trace_async(query_text="q", user_role="student", latency_retrieval_ms=42)
    finally:
        reset_tracker(token)
    assert recorded_trace["latency_retrieval_ms"] == 42


def test_semantic_understanding_keeps_the_clause_constraints():
    from pipeline.aura_chat_graph import _inherit_clause_constraints
    from pipeline.understanding.schemas import ResolvedQuestion, UnderstandingResult, FollowUpType

    clause = types.SimpleNamespace(clause_id="C1", constraint_ids=("N2:ACTION:0",))
    other = types.SimpleNamespace(clause_id="C2", constraint_ids=("N2:ACTION:1",))
    compound = types.SimpleNamespace(clauses=(clause, other))
    question = ResolvedQuestion("Q1", ("C1",), "Give me academic calendar",
                                "Give me academic calendar", FollowUpType.NEW)
    result = UnderstandingResult("Give me academic calendar", (question,), FollowUpType.NEW)

    fixed = _inherit_clause_constraints(result, compound)
    assert fixed.question_records[0].inherited_constraint_ids == ("N2:ACTION:0",)
    # Without clauses nothing changes.
    assert _inherit_clause_constraints(result, None) is result
