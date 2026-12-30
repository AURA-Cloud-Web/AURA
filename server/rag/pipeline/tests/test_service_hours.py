from types import SimpleNamespace as NS

import pytest

from pipeline.retrieval.relevance import fallback_relevance
from pipeline.retrieval.service_hours import hours_hits
from pipeline.tests.helpers_rag import build_bm25_corpus
from pipeline.tests.test_retrieval_failover_and_relevance import _evidence_doc, _hosted_scores, _run_planned


def entry(key, title, text, **extra):
    return _evidence_doc(key, title=title, text=text, relative_path=f"data/infrastructure/{key}.md",
                         applicability_scope="global", **extra)


@pytest.fixture
def rows():
    return [
        entry("room", "Resource Centre", "The Resource Centre (RC) is the Library of our university. "
              "RC timings are as follows:\n* 9.30 a.m. to 12.00 midnight during the semester\n"
              "* 9.30 a.m. to 2.00 a.m. during examinations"),
        entry("desk", "Student Services", "Open daily 08:00–16:30", h2="Printing Desk"),
        entry("fitness", "Sports", "Time: 6:00 AM – 10:00 AM. Access: students", h2="Gym Timings",
              authorization=["student"]),
        entry("policy", "Library Usage Policy", "Borrow up to 4 books for 10 days."),
        entry("event", "Campus Conference", "Registration opens 6 AM to 8 AM. Venue near the library."),
    ]


@pytest.mark.parametrize("query,key", [
    ("What are the library timings?", "room"),
    ("When does the library close during exams?", "room"),
    ("Resource center opening hours", "room"),
    ("What time does the RC open?", "room"),
    ("Printing desk closing time", "desk"),
    ("What are the gym timings?", "fitness"),
])
def test_schedule_before_top_k(tmp_path, rows, query, key):
    source = next(r["metadata"] for r in rows if r["id"] == key)
    distractors = [entry(str(i), "Opening hours and timings", "Open daily 8 AM to 11 AM") for i in range(40)]
    b = build_bm25_corpus(tmp_path, [r["metadata"] for r in rows + distractors])
    assert b.retrieve(query, top_k=1)[0]["id"] == key
    assert fallback_relevance(query, source) == 1.0


def test_cross_folder_recovery_keeps_citation(monkeypatch, rows):
    result = _run_planned(monkeypatch, "What are the library timings?", [rows[3]],
                          _hosted_scores({"policy": .97}), folders=("student_services",), chunks=rows)
    assert "midnight" in result["context"].split("</doc>")[0]
    assert result["sources"][0]["path"].endswith("/room.md")


def test_hours_do_not_relax_permissions_or_replace_other_subjects(rows):
    b = NS(chunks=[r["metadata"] for r in rows])
    assert not hours_hits(b, "Gym timings", ["public"], None)
    assert not hours_hits(b, "Gym timings", ["student"], NS(document_is_eligible=lambda m: False))
    for q in ("Library borrowing rules", "North library timings", "Exam dates", "When does registration end?"):
        assert not hours_hits(b, q, ["public"], None)
    assert not hours_hits(NS(chunks=[rows[4]["metadata"]]), "Library timings", ["public"], None)


def test_specific_period_outranks_general_hours():
    common = entry("general", "Printing Desk", "Opening hours: 9 AM to 7 PM")
    special = entry("holiday", "Printing Desk", "Holiday hours: 10 AM to 4 PM")
    b = NS(chunks=[common["metadata"], special["metadata"]])
    assert hours_hits(b, "Printing desk holiday opening and closing hours", ["public"], None)[0]["id"] == "holiday"


def test_scheduled_class_is_not_service_availability():
    m = entry("class", "Studio", "Time: 12:00 to 14:00")["metadata"]
    m["applicability_scope"] = "curriculum"
    assert not hours_hits(NS(chunks=[m]), "Studio opening hours", ["public"], None)
