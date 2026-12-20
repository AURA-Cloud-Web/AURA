"""Conversational understanding, fast-path greetings/profiles, and Hinglish/overload routing tests."""

from types import SimpleNamespace

import pytest

from personal_query_classifier import PersonalQueryClassifier, is_pure_profile_query
from pipeline.aura_chat import is_greeting_or_meta
from pipeline.aura_chat_graph import PERSONAL_RECORDS_UNAVAILABLE_RESPONSE, AuraChatGraph, SimpleIdentity
from pipeline.exceptions import RAGPipelineError
from pipeline.guardrails.query_guardrail import IMPLICIT_DAU_PAT, QueryGuardrail, Verdict
from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
from pipeline.retrieval.query_planner import rewrite_personalized_academic_query
from pipeline.retrieval.query_rewriter import QueryRewriter
from pipeline.timetable import agent as timetable_agent_mod


@pytest.fixture
def student_identity():
    return SimpleIdentity({
        "erp_id": "202401001",
        "role": "student",
        "full_name": "Aarav Sharma",
        "roll_number": "202401001",
        "program": "B.Tech. (ICT)",
        "branch": "ICT",
        "current_sem": 5,
        "email": "202401001@dau.ac.in",
    })


@pytest.mark.parametrize(
    "query",
    [
        "What clubs are here?",
        "What events are happening?",
        "Where is the canteen?",
        "What facilities are available?",
        "What hostel rules exist?",
        "Where is the library?",
        "What buses are available?",
        "What courses are offered?",
    ],
)
def test_implicit_dau_queries(monkeypatch, query):
    off_topic_response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="OFF_TOPIC"))])
    monkeypatch.setattr(
        "pipeline.guardrails.query_guardrail.InferenceRouter.call_with_rotation",
        lambda *_a, **_kw: off_topic_response,
    )
    assert IMPLICIT_DAU_PAT.search(query)
    assert QueryGuardrail().classify(query) == Verdict.SAFE


@pytest.mark.parametrize(
    "query",
    [
        "Who am I?",
        "What is my name?",
        "What course am I enrolled in?",
        "Which branch am I in?",
        "What semester am I currently in?",
        "What is my roll number?",
        "What is my email?",
    ],
)
def test_pure_profile_queries(query):
    assert is_pure_profile_query(query)
    res = PersonalQueryClassifier().classify(query)
    assert res["type"] == "PERSONAL"
    assert res["intent"] == "PROFILE"


def test_conversation_continuation(monkeypatch):
    history = [
        {"role": "user", "content": "Tell me about DAU clubs."},
        {"role": "assistant", "content": "DAU has over 20 active student clubs."},
    ]
    followup = "Which one is the biggest?"
    rewritten = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Which DAU student club is the biggest?"))])
    monkeypatch.setattr(
        "pipeline.retrieval.query_rewriter.InferenceRouter.call_with_rotation",
        lambda *_a, **_kw: rewritten,
    )
    assert QueryRewriter().rewrite(followup, history) == "Which DAU student club is the biggest?"

    def _down(*_a, **_kw):
        raise RuntimeError("inference down")

    monkeypatch.setattr("pipeline.retrieval.query_rewriter.InferenceRouter.call_with_rotation", _down)
    assert QueryRewriter().rewrite(followup, history) == followup


@pytest.mark.parametrize(
    "greeting",
    [
        "Hi",
        "Hello",
        "Good morning",
        "Good afternoon",
        "Good evening",
        "How are you?",
        "Have a nice day",
        "Thank you",
        "Bye",
        "See you",
        "Good night",
    ],
)
def test_greetings_fast_path(greeting):
    assert is_greeting_or_meta(greeting)


def test_personalized_academic_queries_rewriting(student_identity):
    rewritten = rewrite_personalized_academic_query("What is the credit structure of my program?", identity=student_identity)
    assert "ICT" in rewritten
    assert "Dhirubhai Ambani University" in rewritten


def test_program_based_query_rewriting(student_identity):
    assert rewrite_personalized_academic_query("What electives can I take?", identity=student_identity) is not None


@pytest.mark.parametrize(
    "query",
    [
        "Who am I?",
        "Which course am I enrolled in?",
        "What branch am I studying?",
        "What subjects do I have?",
    ],
)
def test_wellness_false_positives_exclusion(query):
    assert not WellnessGuardrail().check(query)


def test_hinglish_followup_and_capabilities_routing():
    for q in (
        "kal kya hai mera",
        "when i am free",
        "i have class tmrw?",
        "my next lecture when",
        "show my time table pls",
    ):
        assert timetable_agent_mod.is_own_timetable_query(q), q

    hist = [
        {"role": "user", "content": "Show my timetable tomorrow."},
        {"role": "assistant", "content": "Tomorrow (Monday) you have IT314 at 08:00."},
    ]
    for fq in ("Show me tomorrow.", "What about Friday?", "What about after lunch?", "Same time."):
        assert timetable_agent_mod.is_own_timetable_followup(fq, hist), fq

    assert is_greeting_or_meta("What can you help me with?")
    assert is_greeting_or_meta("Hi, what can you help a faculty member with?")

    graph = AuraChatGraph.__new__(AuraChatGraph)
    ans = AuraChatGraph._n_greeting_check(graph, {"query": "What can you help me with?", "history": []})["result"]["answer"]
    assert "Timetable" in ans and "Alumni" not in ans and "placement" not in ans.lower()


def test_agent_429_does_not_degrade_to_erp_refusal():
    def failing_run(**_kw):
        raise RAGPipelineError("API request failed with retryable status 429: Rate limit reached")

    fake = SimpleNamespace(
        timetable_agent=SimpleNamespace(run=failing_run),
        _tool_role=AuraChatGraph._tool_role,
    )
    out = AuraChatGraph._n_timetable_read(
        fake,
        {"query": "What classes do I have on Friday?", "identity": SimpleIdentity({"role": "student", "erp_id": "DEMO123"}), "history": []},
    )
    assert out["result"] is not None
    assert out["result"]["failure_stage"] == "vllm_timeout"
    assert PERSONAL_RECORDS_UNAVAILABLE_RESPONSE not in out["result"]["answer"]
