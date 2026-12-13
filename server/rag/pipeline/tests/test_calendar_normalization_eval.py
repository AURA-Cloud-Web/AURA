"""Tests for the Calendar & Timetable Semantic Query Normalization eval harness."""

from __future__ import annotations

import os
import sys
from pathlib import Path

RAG_DIR = Path(__file__).resolve().parents[2]
SERVER_DIR = RAG_DIR.parent
for _p in (str(SERVER_DIR), str(RAG_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from eval.calendar_normalization_eval import (
    EVAL_DATASET,
    render_markdown_report,
    run_evaluation,
)


def test_eval_dataset_covers_all_required_groups():
    groups = {c.group for c in EVAL_DATASET}
    expected_groups = {
        "view_schedule",
        "next_class",
        "cohort_timetable",
        "find_free_time",
        "check_conflicts",
        "create_study_plan",
        "schedule_session",
        "create_reminder",
        "reschedule_event",
        "cancel_event",
        "phase1_ops",
        "phase3_4_ops",
        "ambiguity",
        "unsupported",
        "non_calendar",
        "regression_deterministic",
        "provider_failure",
    }
    assert expected_groups.issubset(groups)
    assert len(EVAL_DATASET) >= 50


def test_offline_evaluation_meets_all_section12_invariants():
    before_groq = os.environ.get("GROQ_API_KEY")
    before_gemini = os.environ.get("GEMINI_API_KEY")

    report = run_evaluation(live=False)

    assert os.environ.get("GROQ_API_KEY") == before_groq
    assert os.environ.get("GEMINI_API_KEY") == before_gemini

    assert report["mode"] == "offline"
    assert report["total_cases"] == len(EVAL_DATASET)
    assert report["passed_cases"] == report["total_cases"]
    assert report["intent_classification_accuracy"] == 1.0
    assert report["semantic_normalization_accuracy"] == 1.0
    assert report["spelling_correction_success_rate"] == 1.0
    assert report["false_positive_rate"] == 0.0
    assert report["unsupported_intent_rejection_accuracy"] == 1.0
    assert report["clarification_accuracy"] == 1.0
    assert report["existing_intent_regression_rate"] == 0.0
    assert report["provider_failure_recovery_rate"] == 1.0
    assert report["end_to_end_success_rate"] == 1.0
    assert 0.0 < report["llm_invocation_rate"] < 1.0
    assert report["cache_hit_rate"] > 0.0
    assert report["prompt_tokens"] > 0
    assert report["completion_tokens"] > 0

    b = report["breakdown"]
    assert b["correct_intent_incorrect_entities"] == 0
    assert b["incorrect_intent"] == 0
    assert b["unsupported_accepted"] == 0
    assert b["correct_clarification"] >= 7
    assert b["incorrect_clarification"] == 0
    assert b["downstream_failure"] == 0
    assert b["plausibility_or_fastpath_skips"] >= 10


def test_markdown_report_rendering():
    report = run_evaluation(live=False)
    md = render_markdown_report(report)
    for expected_label in (
        "Intent Classification Accuracy",
        "Semantic Normalization Accuracy",
        "Spelling Correction Success Rate",
        "False Positive Rate",
        "Unsupported Intent Rejection Accuracy",
        "Clarification Accuracy",
        "Existing Intent Regression Rate",
        "Provider Failure Recovery Rate",
        "LLM Invocation Rate",
        "Cache Hit Rate",
        "Avg Normalization Latency",
        "correct_intent_incorrect_entities",
        "incorrect_intent",
        "unsupported_accepted",
        "correct_clarification",
        "incorrect_clarification",
        "downstream_failure",
    ):
        assert expected_label in md
