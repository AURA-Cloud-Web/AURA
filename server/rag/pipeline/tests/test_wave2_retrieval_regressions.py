from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.query_guardrail import (
    _public_person_names,
    matches_campus_directory_query,
)
from pipeline.retrieval import planned_retrieval as planned
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.query_planner import resolve_course_name_to_code
from personal_query_classifier import NAME_SETTING_PAT


def test_bm25_field_operators_compose_and_handle_lists():
    matcher = BM25Retriever.__new__(BM25Retriever)
    metadata = {"course_code": "IT314 / CS314", "semester": 4, "tags": ["required"], "flag": True}
    assert matcher._matches_filter(metadata, {"course_code": {"$eq": "IT314", "$in": ["CS314"]}})
    assert matcher._matches_filter(metadata, {"semester": {"$gte": 4, "$lt": 5, "$exists": True}})
    assert not matcher._matches_filter(metadata, {"semester": {"$gte": 4, "$lt": 4}})
    assert not matcher._matches_filter(metadata, {"tags": {"$ne": "required"}})
    assert not matcher._matches_filter(metadata, {"flag": {"$gt": 0}})
    assert matcher._matches_filter(metadata, {"missing": {"$exists": False}})
    with pytest.raises(ValueError, match="Unsupported BM25"):
        matcher._matches_filter(metadata, {"semester": {"$eq": 3, "$bogus": 1}})


def test_fusion_preserves_entity_hits_and_rank_when_entity_budget_is_full():
    higher = {"id": "higher"}
    lower = {"id": "lower", "entity_match": True}
    fused = planned.fuse([[higher, lower], [{**higher, "entity_match": True}, lower]], [])
    assert fused[0]["entity_match"] is True
    assert [row["id"] for row in planned.cap_candidates(fused, [], limit=1)] == ["higher"]


def test_public_person_index_uses_public_headings_and_known_initials():
    names = _public_person_names([
        {"cluster": "people", "h2": "Test Scholar", "authorization": ["public"]},
        {"cluster": "achievements", "h3": "Test Achiever (Batch 2013)", "authorization": ["public"]},
        {"cluster": "faculty", "title": "Test Professor", "authorization": ["public"]},
        {"cluster": "alumni", "title": "Restricted Person", "authorization": ["superadmin"]},
    ], {"TP": "Test Professor"})
    assert matches_campus_directory_query("Who is Test Scholar?", names)
    assert matches_campus_directory_query("Who is Test Achiever?", names)
    assert matches_campus_directory_query("Who is TP?", names)
    assert not matches_campus_directory_query("Who is Restricted Person?", names)
    assert not matches_campus_directory_query("What is Test Scholar's CGPA?", names)


@pytest.mark.parametrize("query", ["I am confused", "I'm studying", "I am an alumnus", "I am depressed", "I am applying"])
def test_name_setting_distinguishes_states_and_declared_names(query):
    assert not NAME_SETTING_PAT.fullmatch(query)
    assert NAME_SETTING_PAT.fullmatch("My name is Test Scholar")


def test_course_lookup_chooses_longest_whole_name(monkeypatch):
    monkeypatch.setattr("pipeline.retrieval.query_planner._course_name_index",
                        lambda: {"data": ["SHORT"], "data science": ["LONG"]})
    assert resolve_course_name_to_code("what is Data Science?", {"course_name": "Data Science"})["course_code"] == "LONG"
    assert "course_code" not in resolve_course_name_to_code("metadata", {"course_name": "metadata"})


def test_mixed_personal_turn_clears_public_folder_plan():
    graph = AuraChatGraph.__new__(AuraChatGraph)
    plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [
        {"query": "Hostel policy", "folders": ["student_services"]},
    ]}
    graph.pipeline = NS(planner=NS(plan_turn=Mock(return_value=plan)))
    state = graph._n_plan_turn({"query": "Sync my timetable to Google Calendar and what is the hostel policy?", "folder_plan": plan})
    assert state["folder_plan"] == {}
    assert "query_type" not in state


def test_scoped_answer_profile_preserves_display_name():
    graph = AuraChatGraph.__new__(AuraChatGraph)
    scope = NS(programme_id="btech-ict", degree_level="undergraduate",
               admission_year=2024, current_semester=3, branch_id=None)
    profile = graph._answer_profile({"academic_scope": scope, "display_profile": {"name": "Test Student"}})
    assert profile["name"] == "Test Student"
    assert profile["programme"] == "btech-ict"


@pytest.mark.parametrize("row", [{"index": 0}, {"index": 0, "relevance_score": True}, {"index": 0, "relevance_score": 2}])
def test_voyage_validates_score_and_falls_back(monkeypatch, row):
    monkeypatch.setenv("RERANKER_MODE", "voyage")
    monkeypatch.setenv("VOYAGE_API_KEY", "synthetic-test-key")
    monkeypatch.setenv("PINECONE_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(planned, "_rerank_retry_at", 0.0)
    candidate = {"id": "candidate", "metadata": {"faculty_name": ["Alpha Person", "Beta Person"]}}
    response = Mock()
    response.json.return_value = {"data": [row]}
    session = NS(post=Mock(return_value=response))
    monkeypatch.setattr(planned, "_get_voyage_session", lambda: session)
    pinecone = Mock(return_value=[candidate])
    monkeypatch.setattr(planned, "hosted_rerank", pinecone)

    assert planned.rank_candidates("question", [candidate]) == ([candidate], "voyage_fallback_pinecone")
    pinecone.assert_called_once_with("question", [candidate])
    assert session.post.call_args.kwargs["json"]["documents"] == ["Faculty: Alpha Person, Beta Person"]


def test_voyage_ranks_candidates_at_the_configured_endpoint(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "voyage")
    monkeypatch.setenv("VOYAGE_API_KEY", "synthetic-test-key")
    monkeypatch.setenv("VOYAGE_API_URL", "https://ai.mongodb.com/v1/")
    monkeypatch.setattr(planned, "_rerank_retry_at", 0.0)
    first = {"id": "first", "metadata": {"faculty_name": ["Alpha Person"]}}
    second = {"id": "second", "metadata": {"faculty_name": ["Beta Person"]}}
    response = Mock()
    response.json.return_value = {"data": [{"index": 1, "relevance_score": 0.9},
                                           {"index": 0, "relevance_score": 0.2}]}
    session = NS(post=Mock(return_value=response))
    monkeypatch.setattr(planned, "_get_voyage_session", lambda: session)

    ranked, degraded = planned.rank_candidates("question", [first, second])

    assert degraded is None
    assert [c["id"] for c in ranked] == ["second", "first"]
    assert ranked[0]["relevance_score"] == 0.9
    assert session.post.call_args.args[0] == "https://ai.mongodb.com/v1/rerank"


def test_directory_no_evidence_returns_source_free_clarification():
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = NS(get_context=Mock(return_value={"chunks": [], "sources": []}))
    result = graph._n_public_rag({"query": "Who is Unlisted Person?", "query_type": "PUBLIC", "history": []})["result"]
    assert "department, course, or club" in result["answer"]
    assert result["sources"] == []


def test_stream_redaction_preserves_markdown_line_breaks():
    answer = "Here are the hours:\n\n- Monday: 9 AM\n- Tuesday: 10 AM"
    graph = AuraChatGraph.__new__(AuraChatGraph)
    streamed = []

    def generate(**kwargs):
        for char in answer:
            kwargs["on_delta"](char)
        return answer

    graph.generator = NS(generate=generate)
    result = graph._n_generate({
        "query": "What are the opening hours?",
        "query_type": "PUBLIC",
        "on_delta": streamed.append,
    })["result"]
    assert "".join(streamed) == result["answer"] == answer
