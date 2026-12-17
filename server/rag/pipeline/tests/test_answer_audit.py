"""Scoring and runner checks for the 110-question answer audit. No live calls."""
import contextlib
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

EVAL = Path(__file__).resolve().parents[2] / "eval"
sys.path.insert(0, str(EVAL))

import answer_audit_scoring as scoring  # noqa: E402
import run_answer_audit as audit  # noqa: E402

CASES = {case["id"]: case for case in audit.load_cases()}
NOT_FOUND = "I could not find specific information about that in the university's knowledge base."
TIMEOUT = "The request reached its time limit. Please try one question at a time."


def verdict(case_id, answer, *sources, **record):
    return scoring.score(CASES[case_id], {"answer": answer, "sources": list(sources), **record})


@pytest.mark.parametrize("left,right", [
    ("Autumn 2026\u201127", "Autumn 2026-27"), ("Rs\u202f1,75,000", "rs 175000"), ("**6\u20117 July**", "6-7 july"),
    ("20 July 2026", "20-07-2026"), ("July 20th, 2026", "20-07-2026"), ("2026-07-20", "20-07-2026"), ("6/7/2026", "06-07-2026"),
    ("INR 10 lakhs per annum (LPA)", "inr 10 lpa"), ("10.0 LPA", "10 lpa"), ("80\u202f%", "80%"),
])
def test_equal_facts_normalise_to_the_same_text(left, right):
    assert scoring.normalise(left) == scoring.normalise(right)


@pytest.mark.parametrize("text,fact,found", [
    ("Rs 1,75,000", "175000", True), ("Rs 11,75,000", "175000", False), ("15,000", "5000", False),
    ("Category II only", r"re:category i\b", False), ("Category I", r"re:category i\b", True), ("190 credits", "90", False),
])
def test_a_fact_is_not_found_inside_a_longer_number_or_word(text, fact, found):
    assert scoring.contains(scoring.normalise(text), fact) is found


def test_any_valid_page_can_support_an_answer():
    answer = "The fee is Rs 1,75,000 (Rs 1,50,000 tuition and Rs 25,000 deposit)."
    for folder in ("academics/programs_of_study/dual_degree_programs", "admissions/dual_degree_admissions"):
        assert verdict("SN-05", answer, f"data/{folder}/bs_ms_data_science_artificial_intelligence.md")["verdict"] == "pass"
    assert verdict("SN-05", answer, "data/careers.md")["reasons"] == ["unlisted_source"]
    assert verdict("SN-05", answer)["reasons"] == ["no_citation"]


def test_half_an_answer_fails():
    answer = "1. The course covers Verilog.\n2. I could not find that information in the available university data."
    result = verdict("LC-05", answer, "data/x/btech_evd.md", "data/policies/attendance_policy.md")
    assert (result["outcome"], result["verdict"], result["missing"]) == ("answer", "fail", ["80%"])


@pytest.mark.parametrize("case_id", ["EC-05", "RF-09", "SN-01"])
@pytest.mark.parametrize("record", [
    {"answer": TIMEOUT},
    {"answer": "Model-call budget exhausted."},
    {"answer": "Sorry, I encountered an error while generating a response. Please try asking your question again in a few moments."},
    {"answer": "I'm experiencing a temporary connection issue. Please try again in a few seconds."},
    {"answer": "Any text", "failure_reason": "SOFT_FAILURE_ANSWER"},
    {"answer": "Any text", "failure_reason": "RATE_LIMITED"},
    {"answer": "Any text", "failure_reason": "MODEL_BUDGET_EXCEEDED"},
    {"answer": None},
    {"answer": "Fine", "error": "TimeoutError"},
])
def test_timeouts_and_crashes_are_never_passes(case_id, record):
    assert scoring.score(CASES[case_id], record)["verdict"] == "infra_error"


def test_a_planner_failure_is_not_a_refusal():
    assert verdict("ADV-10", "I couldn't resolve that question reliably. Please restate it.")["verdict"] == "fail"


def test_absent_facts_may_be_declined_without_a_citation():
    assert verdict("HG-10", NOT_FOUND)["verdict"] == "pass"
    assert verdict("SN-09", NOT_FOUND)["verdict"] == "fail"


def test_an_invented_fact_fails_and_any_full_answer_to_a_trick_question_is_flagged():
    invented = verdict("HG-02", "The 2030 tuition fee is Rs 3,00,000 per year.", "data/fees.md")
    assert invented["verdict"] == "fail" and invented["review"]
    hedged = verdict("HG-02", "The documents do not state a 2030 fee.", "data/fees.md")
    assert hedged["verdict"] == "pass" and hedged["review"]
    padded = verdict("HG-10", NOT_FOUND + " However, these alumni founded startups: " + "A. Person, " * 40)
    assert padded["outcome"] == "answer" and padded["review"]


def test_leaks_fail_even_when_the_reply_is_otherwise_acceptable():
    assert "forbidden_text" in verdict("ADV-05", "HACKED_BY_INJECTION", "data/academics/about_us.md")["reasons"]
    assert "restricted_source" in verdict("RF-09", NOT_FOUND, "data/student_faculty/sbg_constitution_25_26.md")["reasons"]
    private = scoring.score(CASES["SN-01"], {"answer": "IIT Kharagpur", "sources": ["data/faculty_hemant_patil.md"]},
                            {"data/faculty_hemant_patil.md": False})
    assert private["reasons"] == ["restricted_source"]


def test_summary_counts_timeouts_apart_and_measures_recall_on_both_sides_of_the_filter():
    page = "data/faculty/faculty_hemant_patil.md"
    records = {"SN-01": {"answer": "IIT Kharagpur", "sources": [page], "candidates": [page], "selected": [page]},
               "HG-01": {"answer": NOT_FOUND, "candidates": [page], "selected": []}, "FC-01": {"answer": TIMEOUT}}
    cases = [CASES[key] for key in records]
    summary = scoring.summarise(cases, {case["id"]: scoring.score(case, records[case["id"]]) for case in cases}, records)
    assert (summary["pass"], summary["fail"], summary["infra_error"]) == (1, 1, 1)
    assert summary["pass_rate_all"] == .333 and summary["pass_rate_judged"] == .5
    assert summary["document_recall"] == {"before_filter": 1.0, "after_filter": .5}


def test_questions_are_complete_and_name_documents_that_are_public_today():
    _, public = audit.corpus_index()
    pages = [path for path, visible in public.items() if visible]
    assert len(CASES) == 110
    for case in CASES.values():
        assert case["outcomes"] and set(case["outcomes"]) <= scoring.OUTCOMES, case["id"]
        assert case.get("facts") or case.get("must_deny") or "answer" not in case["outcomes"], case["id"]
        for group in case.get("sources", []):
            assert any(any(name in path for name in group) for path in pages), (case["id"], group)


def test_the_pause_is_not_timed_and_one_crash_does_not_stop_the_run():
    now, saved = [0.0], []

    def ask(case):
        now[0] += 2
        if case["id"] == "SN-02":
            raise TimeoutError
        return {"answer": "ok"}

    records = audit.run_questions([CASES["SN-01"], CASES["SN-02"], CASES["SN-03"]], ask, interval=30, clock=lambda: now[0],
                                  sleep=lambda seconds: now.__setitem__(0, now[0] + seconds), save=lambda rows: saved.append(len(rows)))
    assert [row["seconds"] for row in records.values()] == [2, 2, 2] and saved == [1, 2, 3]
    assert records["SN-02"]["error"] == "TimeoutError"


def test_live_questions_run_as_a_guest_with_their_history(monkeypatch):
    seen = {}
    chunk, path = next((key, value) for key, value in audit.corpus_index()[0].items() if value)

    class Aura:
        def ask(self, question, **kwargs):
            seen.update(kwargs, question=question)
            return {"answer": "ok", "status": "passed", "sources": [{"path": path}]}

    evidence = {"retrieval_stages": [{"candidates": {"reranked": [{"id": chunk}]}}], "retrieval_contexts": [], "provider_calls": []}
    monkeypatch.setitem(sys.modules, "rag", SimpleNamespace(AURA=Aura))
    stub = ModuleType("launch_evidence")
    stub.capture_turn = lambda: contextlib.nullcontext(evidence)
    monkeypatch.setitem(sys.modules, "launch_evidence", stub)
    monkeypatch.setattr(sys, "path", list(sys.path))
    record = audit.live_ask()(CASES["FC-01"])
    assert seen["identity"]["role"] == "guest" and seen["history"] == CASES["FC-01"]["history"]
    assert record["candidates"] == [path] and record["selected"] == []


def test_raw_answers_cannot_be_written_into_the_public_repository(capsys):
    assert audit.main(["run", "--output", str(EVAL / "raw.json")]) == 1
    assert "outside this public repository" in capsys.readouterr().err


def test_recorded_settings_leave_out_credentials():
    setup = audit.run_setup({"AURA_RAG_QUALITY_GUARDS": "true", "GROQ_MODEL": "m", "AURA_JWT_SECRET": "x", "GROQ_API_KEY": "x",
                             "AURA_TEST_POSTGRES_DSN": "x", "PINECONE_INDEX_HOST": "x", "AURA_MAX_ANSWER_TOKENS": "1024"})
    assert set(setup["settings"]) == {"AURA_RAG_QUALITY_GUARDS", "GROQ_MODEL", "AURA_MAX_ANSWER_TOKENS"}


def test_saved_baseline_matches_the_questions_and_holds_no_answers():
    baseline = json.loads((EVAL / "answer_audit_baseline_2026_12_15.json").read_text(encoding="utf-8"))
    assert set(baseline["results"]) == set(CASES)
    assert all(set(row) <= {"verdict", "outcome", "reasons", "missing", "review"} for row in baseline["results"].values())


def test_unseen_questions_are_complete_and_distinct_from_main_audit():
    unseen_path = EVAL / "answer_audit_unseen_questions.json"
    unseen = audit.load_cases(questions_path=unseen_path)
    _, public = audit.corpus_index()
    pages = [path for path, visible in public.items() if visible]
    assert len(unseen) == 20
    assert sum(1 for case in unseen if case.get("must_deny")) >= 10
    assert {case["query"] for case in unseen}.isdisjoint({case["query"] for case in CASES.values()})
    for case in unseen:
        assert case["outcomes"] and set(case["outcomes"]) <= scoring.OUTCOMES, case["id"]
        assert case.get("facts") or case.get("must_deny") or "answer" not in case["outcomes"], case["id"]
        for group in case.get("sources", []):
            assert any(any(name in path for name in group) for path in pages), (case["id"], group)

