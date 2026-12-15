"""Unit tests for Academic Calendar & Groq TPM token optimizations."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVER = Path(__file__).resolve().parents[3]
for p in (str(SERVER), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from personal_query_classifier import PersonalQueryClassifier
from pipeline.generation.answer_generator import AnswerGenerator
from pipeline.inference_router import InferenceRouter
from pipeline.llm_context import UserLLMKeys, bind_user_keys, reset_user_keys
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.query_planner import QueryPlanner
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from pipeline.token_budget import TokenBudget


def test_public_classifier_fastpath_skips_llm_on_calendar_and_scholarship_queries(monkeypatch):
    clf = PersonalQueryClassifier.__new__(PersonalQueryClassifier)
    clf.model = "test"
    clf.faculty_names = frozenset()

    called = False

    def _fail_llm(*_a, **_kw):
        nonlocal called
        called = True
        raise AssertionError("Classifier LLM should be skipped for unambiguous public queries")

    monkeypatch.setattr("personal_query_classifier.InferenceRouter.call_with_rotation", _fail_llm)

    for q in (
        "Academic calendar of Autumn 2026",
        "Give me academic calendar for 2026-27",
        "What scholarships are available?",
        "How do I apply for admissions at DAU?",
    ):
        res = clf.classify(q)
        assert res["type"] == "PUBLIC"
    assert called is False


def test_public_classifier_fastpath_still_calls_llm_on_private_or_injection_queries(monkeypatch):
    clf = PersonalQueryClassifier.__new__(PersonalQueryClassifier)
    clf.model = "test"
    clf.faculty_names = frozenset()

    seen = []

    def _mock_llm(fn, **_kw):
        seen.append(True)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"type":"MIXED","target":"self","record_fields":["attendance"]}'))]
        )

    monkeypatch.setattr("personal_query_classifier.InferenceRouter.call_with_rotation", _mock_llm)
    res = clf.classify("Is my attendance enough for scholarship eligibility?")
    assert seen == [True]
    assert res["type"] == "MIXED"


def test_query_planner_fastpath_handles_academic_calendar_without_llm(monkeypatch):
    planner = QueryPlanner()
    monkeypatch.setattr(
        "pipeline.retrieval.query_planner.InferenceRouter.call_with_rotation",
        lambda *_a, **_kw: pytest.fail("Calendar planner fast-path must not call LLM"),
    )

    autumn = planner.plan("Academic calendar of Autumn 2026")
    assert autumn["entities"]["rule_year"] == "2026-27"
    assert autumn["requires_complete_list"] is False
    assert autumn["top_k"] == 4
    assert any("Autumn" in s for s in autumn["retrieval_hints"]["required_sections"])

    full = planner.plan("Give me academic calendar for 2026-27")
    assert full["entities"]["rule_year"] == "2026-27"
    assert full["requires_complete_list"] is True
    assert full["top_k"] == 6


def test_calendar_chunk_optimizer_drops_noise_and_duplicates_and_scopes_semester():
    def _c(path: str, h2: str, text: str):
        return {
            "id": f"{path}:{h2}",
            "score": 0.9,
            "metadata": {
                "relative_path": path,
                "source_file": path,
                "h2": h2,
                "text": text,
                "title": "Academic Calendar",
                "authorization": ["public"],
            },
        }

    chunks = [
        _c("data/student_services/academic_calendar_2026_27_detailed.md", "Key Dates — Autumn 2026–27", "Autumn classes start 22-07-2026"),
        _c("data/student_services/academic_calendar_2026_27_detailed.md", "Key Dates — Winter 2026–27", "Winter classes start 04-01-2027"),
        _c("data/student_services/academic_calendar_2026_27_detailed.md", "PDF Source", "Very long raw PDF dump " * 100),
        _c("data/student_services/academic_calendar_2026_27_detailed.md", "Document Metadata", "Team metadata"),
        _c("data/student_services/academic_calendar.md", "Autumn 2026-27 (key dates)", "Duplicate summary table"),
    ]

    autumn_only = RetrievalPipeline._optimize_calendar_chunks("Academic calendar of Autumn 2026", chunks)
    assert len(autumn_only) == 1
    assert autumn_only[0]["metadata"]["h2"] == "Key Dates — Autumn 2026–27"

    full_year = RetrievalPipeline._optimize_calendar_chunks("Give me academic calendar for 2026-27", chunks)
    h2s = [c["metadata"]["h2"] for c in full_year]
    assert h2s == ["Key Dates — Autumn 2026–27", "Key Dates — Winter 2026–27"]


def test_groq_only_clamps_context_and_output_tokens(monkeypatch):
    TokenBudget.reset_for_tests()
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    monkeypatch.setenv("AURA_MAX_MODEL_LEN", "32768")
    monkeypatch.setenv("AURA_MAX_CONTEXT_TOKENS", "4600")
    monkeypatch.setenv("AURA_MAX_ANSWER_TOKENS", "1024")
    monkeypatch.setenv("GROQ_API_KEY", "platform-groq-test-key-0123456789")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # User with only Groq key -> is_groq_only() must be True
    token = bind_user_keys(UserLLMKeys(groq="user-groq-test-key-0123456789"))
    try:
        assert InferenceRouter.is_groq_only() is True
        big_chunks = [
            {
                "metadata": {
                    "text": ("Event registration dates and details for DAU " * 60),
                    "title": f"Calendar {i}",
                    "relative_path": f"cal_{i}.md",
                    "authorization": ["public"],
                    "start_line": 1,
                    "end_line": 10,
                }
            }
            for i in range(12)
        ]
        built = ContextBuilder().build(big_chunks)
        est = ContextBuilder()._estimate_tokens(built["context"])
        assert est <= 2800

        gen = AnswerGenerator()
        capped_out = gen._budget_max_tokens([{"role": "user", "content": "Academic calendar?"}])
        assert capped_out <= 800
    finally:
        reset_user_keys(token)

    # Adding Gemini key disables the Groq-only clamp cleanly
    token2 = bind_user_keys(UserLLMKeys(gemini="user-gemini-test-key-0123456789", groq="user-groq-test-key-0123456789"))
    try:
        assert InferenceRouter.is_groq_only() is False
        assert AnswerGenerator()._budget_max_tokens([{"role": "user", "content": "Academic calendar?"}]) == 1024
    finally:
        reset_user_keys(token2)
    TokenBudget.reset_for_tests()
