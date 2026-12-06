from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from api.request_context import AcademicScope
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


class _ImmediateFuture:
    def __init__(self, value):
        self._value = value

    def result(self):
        return self._value


class _ImmediateExecutor:
    def submit(self, function, *args):
        return _ImmediateFuture(function(*args))


def _scope(course_codes=(), enrollment_snapshot_id=None):
    return AcademicScope(
        erp_id="202401001",
        identity_version=1,
        admission_year=2024,
        programme_id="btech-ict",
        branch_id=None,
        department_id="ICT",
        degree_level="undergraduate",
        profile_version=1,
        academic_status="active",
        expected_graduation_year=2028,
        curriculum_version=None,
        regulation_version=None,
        enrollment_snapshot_id=enrollment_snapshot_id,
        current_semester=3,
        registered_course_codes=course_codes,
        elective_course_codes=(),
        profile_stale=False,
        enrollment_stale=False,
    )


def _contains_field(metadata_filter, field):
    if not isinstance(metadata_filter, dict):
        return False
    if field in metadata_filter:
        return True
    return any(
        _contains_field(item, field)
        for value in metadata_filter.values()
        if isinstance(value, list)
        for item in value
    )


def _pipeline_for_get_context(plan):
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.executor = _ImmediateExecutor()
    pipeline.planner = SimpleNamespace(plan=lambda *args: plan)
    pipeline.rewriter = MagicMock()
    pipeline._retrieve_dual_path = MagicMock(return_value=[])
    pipeline.entity_retriever = None
    pipeline.reranker = SimpleNamespace(rerank=lambda **kwargs: [])
    pipeline.builder = SimpleNamespace(
        build=lambda *args, **kwargs: {
            "context": "<context>\n</context>",
            "sources": [],
        }
    )
    pipeline.chunk_by_coordinate = {}
    return pipeline


def test_generic_student_query_reuses_speculation_without_hard_program_filter():
    plan = {
        "top_k": 5,
        "entities": {},
        "retrieval_intent": "general",
        "query_decomposition": [],
        "retrieval_hints": {},
        "expanded_terms": [],
    }
    pipeline = _pipeline_for_get_context(plan)

    result = pipeline.get_context(
        "What is the hostel policy?",
        user_role="student",
        academic_scope=_scope(),
    )

    pipeline._retrieve_dual_path.assert_called_once()
    speculative_plan = pipeline._retrieve_dual_path.call_args.args[1]
    assert speculative_plan.get("entities", {}) == {}
    assert speculative_plan["scope_entities"]["program_name"] == "B.Tech. (ICT)"
    assert result["plan"]["entities"] == {}
    assert pipeline._build_metadata_filter(result["plan"]) is None


@pytest.mark.parametrize(
    ("raw_year", "years"),
    [
        ("2026", ["2026"]),
        ("2026–27", ["2026–27"]),
        (["2026-27"], ["2026-27"]),
        (["2025-26", "2026-27", "2025-26", None, ""], ["2025-26", "2026-27"]),
        (2026, ["2026"]),
        (None, []),
        ([], []),
    ],
)
def test_calendar_retrieval_preserves_planner_years(monkeypatch, raw_year, years):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "false")
    pipeline = _pipeline_for_get_context({
        "entities": {"rule_year": raw_year},
        "retrieval_hints": {"required_sections": ["Calendar"]},
    })

    result = pipeline.get_context(
        "What date did the academic calendar publish for the closing day of the anniversary events?",
        user_role="guest",
    )

    retrieval_query, plan = pipeline._retrieve_dual_path.call_args.args[:2]
    assert retrieval_query.endswith(" ".join(["Calendar", *years]))
    assert plan["retrieval_hints"]["required_sections"] == ["Calendar", *years]
    assert plan["entities"].get("rule_year") == (years or None)
    assert result["plan"]["temporal_intent"] is bool(years)


def test_explicit_programme_query_retains_hard_filter():
    plan = {
        "top_k": 5,
        "entities": {"program_name": "B.Tech. (MnC)"},
        "entity_confidence": 0.95,
        "retrieval_intent": "program_overview",
        "query_decomposition": [],
        "retrieval_hints": {},
        "expanded_terms": [],
    }
    pipeline = _pipeline_for_get_context(plan)

    result = pipeline.get_context(
        "Tell me about B.Tech MnC",
        user_role="student",
        academic_scope=_scope(),
    )

    assert pipeline._retrieve_dual_path.call_count == 2
    assert result["plan"]["entities"]["program_name"] == "B.Tech. (MnC)"
    assert pipeline._build_metadata_filter(result["plan"]) == {
        "program_name": {"$in": ["B.Tech. (MnC)"]}
    }


def test_single_named_curriculum_restatement_uses_full_public_search(monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "false")
    plan = {
        "entities": {"program_name": "M.Tech EC"},
        "entity_confidence": 0.95,
        "retrieval_intent": "program_curriculum",
        "query_decomposition": ["M.Tech EC core courses common to specializations"],
    }
    pipeline = _pipeline_for_get_context(plan)
    query = "Which first-semester core courses are common to all M.Tech EC specializations under the 2022–23 rules?"

    assert pipeline._scatter_gather_filter(plan, query) is None
    assert pipeline._scatter_gather_filter({}, "Which degrees does DAU offer?") == {
        "category": {"$in": ["program_list"]}
    }
    pipeline.get_context(query, user_role="guest", standalone=True)

    pipeline._retrieve_dual_path.assert_called_once()
    assert pipeline._retrieve_dual_path.call_args.args[0].startswith(query)
    assert pipeline._retrieve_dual_path.call_args.kwargs["public_programme_search"] is True


def test_semantic_entity_fallback_preserves_authorization_and_academic_scope():
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    index = MagicMock()
    index.query.side_effect = [
        {
            "matches": [
                {
                    "id": "filtered",
                    "score": 0.9,
                    "metadata": {"applicability_scope": "global"},
                }
            ]
        },
        {
            "matches": [
                {
                    "id": "fallback",
                    "score": 0.8,
                    "metadata": {"applicability_scope": "global"},
                }
            ]
        },
    ]
    pipeline.retriever = SimpleNamespace(
        index=index,
        embed_query=lambda query: [0.1],
        retrieve=lambda **kwargs: [],
    )
    plan = {
        "top_k": 5,
        "entities": {"program_name": "B.Tech. (ICT)"},
        "entity_confidence": 0.95,
    }

    results = pipeline._retrieve_dual_path(
        "ICT rules",
        plan,
        allowed_roles=["public", "student"],
        academic_scope=_scope(),
    )

    assert {result["id"] for result in results} == {"filtered", "fallback"}
    assert index.query.call_count == 2
    initial_filter = index.query.call_args_list[0].kwargs["filter"]
    fallback_filter = index.query.call_args_list[1].kwargs["filter"]
    assert _contains_field(initial_filter, "program_name")
    assert not _contains_field(fallback_filter, "program_name")
    assert _contains_field(fallback_filter, "authorization")
    assert _contains_field(fallback_filter, "applicability_scope")
    assert _contains_field(fallback_filter, "programme_id")


@pytest.mark.parametrize(
    ("role", "semester", "expect_policy"),
    [("guest", None, True), ("public", None, True), ("student", None, False),
     ("faculty", None, False), ("guest", 2, False)],
)
def test_public_programme_policy_reaches_context_with_incomplete_tag(monkeypatch, role, semester, expect_policy):
    from pipeline.retrieval.bm25_retriever import BM25Retriever
    from pipeline.retrieval.context_builder import ContextBuilder

    for flag in ("AURA_MULTI_QUERY_ENABLED", "AURA_MMR_ENABLED", "AURA_COMPRESSION_ENABLED"):
        monkeypatch.setenv(flag, "false")
    programme = "Advanced Ceramics"
    entities = {"program_name": programme}
    if semester:
        entities["semester"] = semester
    pipeline = _pipeline_for_get_context({
        "entities": entities, "entity_confidence": 0.95, "retrieval_intent": "rules",
        "top_k": 5, "retrieval_hints": {}, "query_decomposition": [], "expanded_terms": [],
    })
    del pipeline._retrieve_dual_path
    pipeline._canonical_program_name = lambda name: name
    pipeline.builder = ContextBuilder()
    pipeline.reranker.rerank = lambda query, results, plan, **kwargs: results
    matcher = BM25Retriever.__new__(BM25Retriever)

    def row(chunk_id, text, score, role_name="public", tag=programme):
        return {"id": chunk_id, "score": score, "metadata": {
            "text": text, "title": chunk_id, "authorization": [role_name],
            "program_name": tag, "semester": "II", "relative_path": f"data/{chunk_id}.md",
        }}

    corpus = [
        row("restricted", "Private bursary notes.", 1.0, role_name="dean"),
        row("policy", "Workshop allowance is seven credits.", 0.99, tag="Engineering"),
        *[row(f"catalogue-{n}", f"General programme overview {n}.", 0.9 - n / 100)
          for n in range(6)],
    ]

    def query_index(*, vector, top_k, include_metadata, filter):
        eligible = [item for item in corpus if matcher._matches_filter(item["metadata"], filter)]
        return {"matches": eligible[:top_k]}

    index = MagicMock()
    index.query.side_effect = query_index
    pipeline.retriever = SimpleNamespace(index=index, embed_query=lambda q: [0.5],
                                         retrieve=MagicMock(return_value=[]), bm25=None)
    result = pipeline.get_context(
        "What workshop allowance is specified in the course handbook for students taking the Advanced Ceramics programme?",
        user_role=role, standalone=True,
    )
    assert ("seven credits" in result["context"]) == expect_policy
    paths = {source["path"] for source in result["sources"]}
    assert ("data/policy.md" in paths) == expect_policy
    assert "data/restricted.md" not in paths
    assert "Private bursary" not in result["context"]
    index.query.assert_called_once()
    predicate = index.query.call_args.kwargs["filter"]
    assert _contains_field(predicate, "authorization")
    assert _contains_field(predicate, "program_name") == (not expect_policy)
    if semester:
        assert _contains_field(predicate, "semester")
    assert any(_contains_field(call.kwargs["metadata_filter"], "program_name")
               for call in pipeline.retriever.retrieve.call_args_list)


def test_registrations_admit_course_scope_regardless_of_enrollment():
    unavailable_scope = _scope()
    empty_snapshot_scope = _scope(enrollment_snapshot_id="snapshot-1")
    populated_scope = _scope(("IT205",))
    it205 = {"applicability_scope": "course", "course_code": "IT205"}
    it999 = {"applicability_scope": "course", "course_code": "IT999"}

    assert unavailable_scope.document_is_eligible(it999)
    assert empty_snapshot_scope.document_is_eligible(it205)
    assert empty_snapshot_scope.document_is_eligible(it999)
    assert populated_scope.document_is_eligible(it205)
    assert populated_scope.document_is_eligible(it999)

    empty_filter = RetrievalPipeline._academic_scope_filter(empty_snapshot_scope)
    populated_filter = RetrievalPipeline._academic_scope_filter(populated_scope)
    assert not _contains_field(empty_filter, "course_code")
    assert not _contains_field(populated_filter, "course_code")
