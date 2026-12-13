"""Regression tests for the lexical context cutoff and evidence eligibility."""
import pytest

from pipeline.retrieval.context_evidence import select_context
from pipeline.retrieval.relevance import fallback_relevance


def hit(text, title="Solar electronics workshop", **fields):
    return {"metadata": {"title": title, "text": text}, **fields}


def test_bounded_selection_prefers_value_to_header():
    first = hit("Registration overview")
    second = hit("Course fee details will follow.")
    answer = hit("Course fee: ₹750")
    pool = [first, second, hit("Fee: ₹900", "Music festival"), answer]
    selected = select_context("Solar electronics workshop fee?", pool, 2)
    assert selected == [first, answer]
    assert pool[1] is second
    assert select_context("Solar electronics workshop fee?", pool, 1) == [first]


@pytest.mark.parametrize("flags", [{"entity_match": True}, {"cross_score": 0.0}])
def test_preserve_entity_or_model_ranking(flags):
    pool = [hit("Opening"), hit("Closing", **flags), hit("Venue: Science building")]
    assert select_context("Solar electronics workshop venue?", pool, 2) == pool[:2]


def test_skip_label_only_and_unrelated_values():
    pool = [hit("Opening"), hit("Closing"), hit("Course fee: ₹900", "Music festival")]
    assert select_context("Solar electronics workshop fee?", pool, 2) == pool[:2]


def test_degree_requires_named_owner_and_credential():
    query = "From which institution did Professor Maya Jones get her doctorate?"
    meta = dict(title="Maya Jones", h2="Education", text="PhD in Physics, Lakeside College")
    assert fallback_relevance(query, meta) == 1.0
    assert not fallback_relevance(query, {**meta, "text": "MSc, Lakeside College"})
    assert not fallback_relevance(query, {**meta, "title": "Maya Singh"})
    assert not fallback_relevance(query.replace("doctorate", "doctorate in 1997"), meta)


def test_event_date_needs_subject_and_actual_date():
    query = "What dates did the QDL 2027 workshop run?"
    meta = dict(title="Workshop", text="QDL 2027 was held from 4-6 July 2027.")
    assert fallback_relevance(query, meta) == 1.0
    assert not fallback_relevance(query, {**meta, "text": "QDL 2027 is planned."})
    assert not fallback_relevance(query, {**meta, "text": "QDL 2025 was held on 5 July 2025."})


def test_numbered_list_is_not_a_rupee_amount():
    pool = [hit("Summary"), hit("Course fee: ₹200"), hit("Sensors and microcontrollers\n2. Design")]
    assert select_context("Solar electronics workshop fees?", pool, 2) == pool[:2]


def test_compact_title_requires_an_attribute_in_the_body():
    query = "Which optics electives are available in EECS?"
    meta = dict(title="Degree in EE and CS", text="Elective basket: Optics")
    assert fallback_relevance(query, meta) == 1.0
    assert not fallback_relevance(query, {**meta, "text": "Elective basket: Robotics"})
    assert not fallback_relevance(query, {**meta, "title": "Degree in ML and AI"})
