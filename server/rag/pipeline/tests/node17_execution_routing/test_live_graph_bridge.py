from types import SimpleNamespace

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.execution_handoff.authorization import request_scope
from pipeline.execution_handoff.schemas import (
    ExecutionHandoff,
    OperationHandoff,
    OperationType,
    Status,
)
from pipeline.intent_planning import Domain, Intent
from pipeline.model_call_budget import model_call_budget


def handoff_state(queries):
    scope = request_scope(None, None, "node17-thread", authenticated=False)
    operations = tuple(
        OperationHandoff(
            operation_id=f"operation-{index}", source_question_ids=(f"question-{index}",),
            source_clause_ids=(), query=query, intent=Intent.PUBLIC, domains=(Domain.LIBRARY,),
            route="public_rag", operation_type=OperationType.READ, target_refs=(), arguments=(),
            evidence_refs=(), folder_candidates=("student_services",), dependency_ids=(),
            condition_refs=(), conditions=(), alternative_group_id=None, constraint_refs=(),
            requires_authorization=False, requires_confirmation=False, confirmation=None, status=Status.READY,
        )
        for index, query in enumerate(queries, 1)
    )
    return {
        "query": " and ".join(queries), "standalone_query": " and ".join(queries),
        "query_type": "PUBLIC", "history": [], "questions": list(queries),
        "rag_questions": list(queries), "thread_id": "node17-thread",
        "handoff_turn_id": "validated-turn",
        "execution_handoff": ExecutionHandoff(
            raw_query=" and ".join(queries), plan_id="validated-turn", scope=scope,
            operations=operations, dependency_order=tuple(op.operation_id for op in operations),
            prohibited_actions=(), global_constraint_refs=(),
        ),
    }


def fixture_retrieval():
    text = "The library opens at 09:00."
    return {
        "chunks": [{"id": "library-hours", "metadata": {"title": "Library hours", "cluster": "student_services"}}],
        "sources": [{"title": "Library hours", "path": "data/library.md", "start_line": 3, "end_line": 5}],
        "citation_map": {1: 0},
        "evidence_texts": {1: text},
        "context": f'<context><doc id="1">{text}</doc></context>',
    }


def test_public_graph_retrieves_synthesizes_and_validates_through_node17(monkeypatch):
    monkeypatch.setenv("AURA_NODE17_PUBLIC_EXECUTION", "true")
    state = handoff_state(("When does the library open?",))
    seen = []
    graph = AuraChatGraph.__new__(AuraChatGraph)

    def get_context(query, history, *, user_role, **kwargs):
        assert user_role == "public"
        assert query == "When does the library open?"
        seen.append("retrieval")
        return fixture_retrieval()

    def generate(**kwargs):
        assert "09:00" in kwargs["context"]
        seen.append("generation")
        return "The library opens at 09:00.\n\n[Sources: 1]"

    graph.pipeline = SimpleNamespace(get_context=get_context)
    graph.generator = SimpleNamespace(generate=generate)
    with model_call_budget(3):
        result = graph._n_public_rag(state)["result"]

    assert seen == ["retrieval", "generation"]
    assert result["node17_status"] == "success"
    assert result["answer"] == "The library opens at 09:00."
    assert result["sources"][0]["path"] == "data/library.md"
    assert result["sources"][0]["start_line"] == 3
    assert result["cache_eligibility"]["eligible"] is True


def test_guarded_retrieval_fallback_is_visible_and_not_cached(monkeypatch):
    monkeypatch.setenv("AURA_NODE17_PUBLIC_EXECUTION", "true")
    graph = AuraChatGraph.__new__(AuraChatGraph)

    def get_context(*args, **kwargs):
        return {**fixture_retrieval(), "degraded": ["reranker_unavailable"]}

    graph.pipeline = SimpleNamespace(get_context=get_context)
    graph.generator = SimpleNamespace(generate=lambda **kwargs: "The library opens at 09:00.\n\n[Sources: 1]")
    with model_call_budget(3):
        result = graph._n_public_rag(handoff_state(("When does the library open?",)))["result"]
    assert result["status"] == "degraded"
    assert result["node17_status"] == "partial_success"
    assert result["failure_reason"] == "RERANKER_UNAVAILABLE"
    assert result["cache_eligibility"]["eligible"] is False


def test_public_batch_keeps_per_requirement_attribution(monkeypatch):
    import json

    from pipeline.inference_router import InferenceRouter

    monkeypatch.setenv("AURA_NODE17_PUBLIC_EXECUTION", "true")
    state = handoff_state(("When does the library open?", "How many credits does EX101 carry?"))
    graph = AuraChatGraph.__new__(AuraChatGraph)
    reads, prompts = [], []

    def get_multi_context(questions, history, **kwargs):
        reads.append(list(questions))
        result = fixture_retrieval()
        result["chunks"][0]["questions"] = [1]
        result["chunks"].append({"id": "course-credits", "questions": [2], "metadata": {"title": "Course credits"}})
        result["sources"].append({"title": "Course credits", "path": "data/credits.md"})
        result["citation_map"][2] = 1
        result["evidence_texts"][2] = "EX101 carries 3 credits."
        return result

    def create(**kwargs):
        payload = json.loads(kwargs["messages"][1]["content"])
        prompts.append(payload)
        assert {item["evidence_id"] for item in payload["evidence"]} == {"operation-1:1", "operation-2:2"}
        sections = {
            item["requirement_id"]: {"claims": [{
                "claim_text": item["content"], "evidence_refs": [item["evidence_id"]],
            }]}
            for item in payload["evidence"]
        }
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"sections": sections})))])

    graph.pipeline = SimpleNamespace(get_multi_context=get_multi_context)
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(InferenceRouter, "call_with_rotation", lambda fn, **_: fn(client))
    with model_call_budget(3):
        result = graph._n_public_rag(state)["result"]
    assert len(reads) == len(prompts) == 1
    assert result["node17_status"] == "success"
    assert [item["path"] for item in result["sources"]] == ["data/library.md", "data/credits.md"]
    assert [req["requirement_id"] for req in result["requirement_outcomes"]] == ["operation-1", "operation-2"]


def test_blocked_handoff_is_not_an_execution_approval():
    from dataclasses import replace

    from pipeline.execution_routing.graph_adapter import _approved_public_operations

    state = handoff_state(("When does the library open?",))
    handoff = state["execution_handoff"]
    state["execution_handoff"] = replace(
        handoff, operations=(replace(handoff.operations[0], status=Status.DENIED),),
    )
    assert _approved_public_operations(state) is None


def test_delegated_dispatch_rejects_stale_or_unapproved_operations():
    from dataclasses import replace

    from pipeline.execution_routing.graph_adapter import verify_graph_dispatch

    state = handoff_state(("When does the library open?",))
    operation = state["execution_handoff"].operations[0]
    assert verify_graph_dispatch(state, (operation,))
    assert not verify_graph_dispatch(state, (replace(operation, operation_id="other"),))
    state["handoff_turn_id"] = "stale-turn"
    assert not verify_graph_dispatch(state, (operation,))


def test_delegated_graph_result_seals_credentials_and_vetoes_action_caching():
    from pipeline.execution_routing.response_pipeline import seal_graph_response

    private = seal_graph_response({"answer": "Bearer sample-fixture-token", "is_personal_data": True})
    assert private["failure_reason"] == "UNAUTHORIZED_DISCLOSURE"
    assert private["cache_eligibility"]["eligible"] is False
    assert "sample-fixture-token" not in str(private)
    card = seal_graph_response({
        "answer": "Draft ready for confirmation.",
        "action_required": {"type": "calendar_plan"},
        "cache_eligibility": {"eligible": True},
    })
    assert card["action_required"]["type"] == "calendar_plan"
    assert card["cache_eligibility"]["eligible"] is False


def test_persistent_validation_failure_withholds_body_and_sse(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from pipeline.execution_routing.schemas import (
        ResponseStatus,
        ResponseValidationIssue,
        ResponseValidationReport,
        ResponseValidationStatus,
        ValidationSeverity,
    )
    from pipeline.tests.node17_execution_routing.conftest import (
        make_exec_input,
        make_unit,
        make_wired_engine,
    )

    engine = make_wired_engine()
    issue = ResponseValidationIssue(
        issue_id="persistent", code="NEGATION_REVERSED", severity=ValidationSeverity.ERROR,
        message="Claim reverses an exclusion", requirement_id="r1", repairable=True,
    )
    validate = AsyncMock(return_value=ResponseValidationReport(ResponseValidationStatus.REPAIR_REQUIRED, [issue]))
    monkeypatch.setattr(engine.response_validator, "validate", validate)
    final = engine.execute_sync(make_exec_input([make_unit()]))
    assert validate.await_count == 2
    assert final.status == ResponseStatus.FAILED
    assert final.citations == []
    assert final.cache_eligibility.eligible is False
    assert final.requirement_outcomes[0].status.value == "blocked"

    async def events():
        return [event async for event in engine.stream(make_exec_input([make_unit()]))]

    result = asyncio.run(events())
    assert result[0]["safe_substitute"] is True
    assert result[0]["citations"] == []


def test_native_retrieval_failure_reaches_existing_recovery_boundary(monkeypatch):
    import pytest

    monkeypatch.setenv("AURA_NODE17_PUBLIC_EXECUTION", "true")
    state = handoff_state(("When does the library open?",))
    graph = AuraChatGraph.__new__(AuraChatGraph)
    attempts = []

    def unavailable(*args, **kwargs):
        attempts.append(1)
        raise ConnectionError("fixture retrieval unavailable")

    graph.pipeline = SimpleNamespace(get_context=unavailable)
    with model_call_budget(3), pytest.raises(ConnectionError, match="fixture retrieval unavailable"):
        graph._n_public_rag(state)
    assert attempts == [1]
