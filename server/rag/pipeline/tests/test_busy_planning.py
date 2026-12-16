"""When the model provider is rate limited, planning gives way to keyword
retrieval and the reply says AURA is busy (#116).

The planning node runs on a stand-in `self`, as in test_personal_tools_routing,
so no model or index is needed.
"""

from types import SimpleNamespace

import pytest

from pipeline.aura_chat_graph import AuraChatGraph, SimpleIdentity
from pipeline.guardrails.query_guardrail import SAFETY_DENIAL_RESPONSE, Verdict
from pipeline.inference_router import ProvidersRateLimited
from pipeline.model_call_budget import BUSY_MESSAGE, model_call_budget, note_rate_limited

QUESTION = "Who heads the robotics lab?"


class _BusyPlanner:
    def __init__(self):
        self.calls = 0

    def plan_turn(self, *_args, **_kwargs):
        self.calls += 1
        note_rate_limited()
        raise ProvidersRateLimited("All LLM providers exhausted after 2 attempts")


class _BrokenPlanner:
    def plan_turn(self, *_args, **_kwargs):
        raise ValueError("Invalid routing intent")


class _Guardrail:
    public_person_names = ()

    def __init__(self, verdict):
        self.verdict = verdict
        self.questions = []

    def classify(self, query, previous_question=None):
        self.questions.append(query)
        return self.verdict


def _graph(planner, verdict):
    return SimpleNamespace(
        pipeline=SimpleNamespace(planner=planner),
        request_context=None,
        guardrail=_Guardrail(verdict),
    )


def _state(query, history=None, summary=""):
    return {
        "query": query,
        "identity": SimpleIdentity({"role": "student", "erp_id": "S1"}),
        "history": history or [],
        "summary": summary,
    }


def _plan(graph, state):
    with model_call_budget(3):
        return AuraChatGraph._n_plan_turn(graph, state)


def test_a_rate_limited_planner_falls_back_to_keyword_retrieval_of_the_whole_question():
    graph = _graph(_BusyPlanner(), Verdict.SAFE)
    out = _plan(graph, _state(QUESTION))
    assert out.get("result") is None
    assert out["folder_plan"]["intent"] == "public_rag"
    assert out["folder_plan"]["sub_queries"] == [{"query": QUESTION, "folders": [], "entities": {}}]
    assert graph.guardrail.questions == [QUESTION]  # a separate safety verdict is required


@pytest.mark.parametrize("verdict", [None, Verdict.UNSAFE, Verdict.OFF_TOPIC])
def test_without_a_safe_verdict_the_fallback_never_retrieves(verdict):
    out = _plan(_graph(_BusyPlanner(), verdict), _state(QUESTION))
    assert (out.get("folder_plan") or {}).get("intent") != "public_rag"
    assert out["result"]["answer"] in (BUSY_MESSAGE, SAFETY_DENIAL_RESPONSE)
    assert out["result"]["answer"] != "" and out["result"].get("sources") == []


def test_a_follow_up_is_not_guessed_from_keywords():
    graph = _graph(_BusyPlanner(), Verdict.SAFE)
    out = _plan(graph, _state("Who heads it?", summary="The student asked about the robotics lab."))
    assert out["result"]["answer"] == BUSY_MESSAGE
    assert out["result"]["failure_reason"] == "RATE_LIMITED"
    assert graph.guardrail.questions == []


def test_an_invalid_plan_keeps_its_existing_reply():
    out = _plan(_graph(_BrokenPlanner(), Verdict.SAFE), _state(QUESTION))
    assert out["result"]["answer"].startswith("I couldn't resolve that question reliably")


def test_a_rate_limited_question_gets_the_busy_reply():
    class _Graph:
        def invoke(self, _state):
            raise ProvidersRateLimited("All LLM providers exhausted after 5 attempts")

    out = AuraChatGraph.chat(SimpleNamespace(_graph=_Graph()), QUESTION)
    assert out["answer"] == BUSY_MESSAGE
    assert out["status"] == "failed"
    assert out["failure_reason"] == "RATE_LIMITED"


def test_a_budget_stop_after_a_rate_limit_gets_the_busy_reply():
    from pipeline.model_call_budget import consume_call

    class _Graph:
        def invoke(self, _state):
            note_rate_limited()
            for _ in range(20):
                consume_call()

    out = AuraChatGraph.chat(SimpleNamespace(_graph=_Graph()), QUESTION)
    assert out["answer"] == BUSY_MESSAGE


# ── the safety check's empty reply ──────────────────────────────────────────

def _guardrail_replying(monkeypatch, content=None, raises=False):
    from pipeline.guardrails.query_guardrail import QueryGuardrail

    def call(fn, *_args, **_kwargs):
        if raises:
            raise RuntimeError("endpoint unreachable")
        message = SimpleNamespace(content=content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr("pipeline.guardrails.query_guardrail.InferenceRouter.call_with_rotation", call)
    return QueryGuardrail()


def test_an_empty_safety_reply_stops_the_question_instead_of_letting_it_through(monkeypatch):
    graph = SimpleNamespace(guardrail=_guardrail_replying(monkeypatch, ""), request_context=None)
    out = AuraChatGraph._n_safety_guardrail(graph, _state(QUESTION))
    assert out["result"]["failure_reason"] == "GUARDRAIL_NO_VERDICT"
    assert out["result"]["sources"] == []


def test_an_unreachable_safety_check_still_fails_open_on_the_public_path(monkeypatch):
    graph = SimpleNamespace(guardrail=_guardrail_replying(monkeypatch, raises=True), request_context=None)
    out = AuraChatGraph._n_safety_guardrail(graph, _state(QUESTION))
    assert out.get("result") is None
    assert out["safety_verdict"] is None


def test_an_empty_reply_for_one_part_of_a_compound_message_stops_it(monkeypatch):
    graph = SimpleNamespace(guardrail=_guardrail_replying(monkeypatch, "   "), request_context=None)
    state = _state("Who heads the robotics lab? And who won the world cup?")
    AuraChatGraph._filter_off_topic(graph, state, ["Who heads the robotics lab?", "Who won the world cup?"])
    assert state["result"]["failure_reason"] == "GUARDRAIL_NO_VERDICT"
