import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from pipeline.langchain_runtime import AuraChatModel, invoke_provider
from pipeline.retrieval.langchain_retrievers import (
    HybridRetriever, compress_candidates, diversify,
)
from pipeline.retrieval.multi_query import generate_queries, merge_ranked
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from pipeline.sampling import answer_top_p


def chunk(id, text="Fee is 100.\nUnrelated notice.\nExceptions apply."):
    return {"id": id, "metadata": {"text": text, "authorization": ["public"],
            "url": "https://example.edu/fees", "start_line": 12, "end_line": 14}}


def model_reply(monkeypatch, value):
    monkeypatch.setattr(AuraChatModel, "invoke", lambda *a, **k: AIMessage(content=json.dumps(value)))


def test_langchain_adapter_preserves_access_filters():
    filters = {"$and": [{"authorization": {"$in": ["public"]}}, {"programme": "ict"}]}
    backend = SimpleNamespace(_retrieve=Mock(return_value=[chunk("a")]))
    result = HybridRetriever(backend=backend, metadata_filter=filters,
                             allowed_roles=["public"], top_k=12).invoke("fees")
    backend._retrieve.assert_called_once_with("fees", 12, filters, ["public"])
    assert result[0].page_content.startswith("Fee is 100")
    assert result[0].metadata["authorization"] == ["public"]


def test_multi_query_bounded_deduplicated_original_retained(monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "true")
    monkeypatch.setenv("AURA_MULTI_QUERY_COUNT", "2")
    model_reply(monkeypatch, ["FEES", None, "Tuition charges", "Course cost", "Another"])
    assert generate_queries("fees") == ["fees", "Tuition charges", "Course cost"]


def test_multi_query_failure_keeps_original(monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "true")
    monkeypatch.setattr(AuraChatModel, "invoke", Mock(side_effect=RuntimeError("offline")))
    assert generate_queries("fees") == ["fees"]


def test_rrf_variants_dedupe_and_preserve_metadata():
    results = merge_ranked([[chunk("a"), chunk("a"), chunk("b")], [chunk("b"), chunk("c")]])
    assert [c["id"] for c in results] == ["b", "a", "c"]
    assert results[0]["metadata"]["start_line"] == 12


def test_mmr_selects_diverse_evidence(monkeypatch):
    monkeypatch.setenv("AURA_MMR_ENABLED", "true")
    monkeypatch.setenv("AURA_MMR_LAMBDA", "0.3")
    backend = SimpleNamespace(embed_query=lambda _: [1, 0],
                              embed_documents=lambda _: [[1, 0], [.999, .001], [.7, .7]])
    candidates = [{**chunk(name), "score": 1.0} for name in ("a", "duplicate", "diverse")]
    assert [c["id"] for c in diversify("fee", candidates, backend, 2)][:2] == ["a", "diverse"]


def test_mmr_keeps_the_reranker_top_chunk(monkeypatch):
    monkeypatch.setenv("AURA_MMR_ENABLED", "true")
    backend = SimpleNamespace(embed_query=lambda _: [1, 0],
                              embed_documents=lambda _: [[.6, .8], [1, 0], [.999, .001]])
    candidates = [chunk("reranked-top"), chunk("highest-cosine"), chunk("near-duplicate")]
    assert diversify("fee", candidates, backend, 2)[0]["id"] == "reranked-top"


def test_stage1_trim_ranks_fused_variants_by_multi_query_score():
    pool = [dict(chunk("consensus"), fusion_score=0.2, multi_query_score=0.05),
            dict(chunk("weak-variant"), fusion_score=1.0, multi_query_score=0.016)]
    assert [c["id"] for c in RetrievalPipeline._trim_stage1_pool(pool, cap=1)] == ["consensus"]


def test_mmr_embedding_outage_keeps_rerank(monkeypatch):
    monkeypatch.setenv("AURA_MMR_ENABLED", "true")
    backend = SimpleNamespace(embed_documents=Mock(side_effect=RuntimeError("offline")))
    candidates = [chunk("a"), chunk("b")]
    assert diversify("fee", candidates, backend, 1) == candidates


def test_ccr_extracts_only_verbatim_lines_preserving_citations(monkeypatch):
    monkeypatch.setenv("AURA_COMPRESSION_ENABLED", "true")
    model_reply(monkeypatch, {"0": [[1, 1], [3, 3]], "1": []})
    source = chunk("a")
    source["metadata"].update(core_text=source["metadata"]["text"], context_before="Unused")
    result = compress_candidates("fee", [source, chunk("b")])
    assert len(result) == 1
    assert result[0]["metadata"]["text"] == "Fee is 100.\nExceptions apply."
    assert result[0]["metadata"]["start_line"] == 12
    assert result[0]["metadata"]["authorization"] == ["public"]
    assert "Unrelated" in source["metadata"]["text"]
    from pipeline.retrieval.context_builder import ContextBuilder
    assert "Unrelated" not in ContextBuilder().build(result)["context"]


@pytest.mark.parametrize("value", [{"0": [[0, 1000]]}, {"0": "invented text"}, [], {"0": []}])
def test_compression_invalid_or_empty_answer_retains_evidence(monkeypatch, value):
    monkeypatch.setenv("AURA_COMPRESSION_ENABLED", "true")
    model_reply(monkeypatch, value)
    source = chunk("a")
    assert compress_candidates("fee", [source])[0]["metadata"]["text"] == source["metadata"]["text"]


def test_existing_streams_are_not_consumed_by_runnable():
    stream = iter(["one", "two"])
    assert invoke_provider(lambda _: stream, object()) is stream
    def generator():
        yield "token"
    stream = generator()
    assert invoke_provider(lambda _: stream, object()) is stream
    assert next(stream) == "token"


@pytest.mark.parametrize("value", ["0", "nan", "1.1", "-0.1"])
def test_invalid_sampling_rejected(monkeypatch, value):
    monkeypatch.setenv("AURA_ANSWER_TOP_P", value)
    with pytest.raises(ValueError):
        answer_top_p()


def test_sampling_default_and_override(monkeypatch):
    monkeypatch.delenv("AURA_ANSWER_TOP_P", raising=False)
    assert answer_top_p() == .15
    monkeypatch.setenv("AURA_ANSWER_TOP_P", ".75")
    assert answer_top_p() == .75


def test_multi_query_pipeline_reuses_role_and_academic_scope(monkeypatch):
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
    from pipeline.llm_context import ContextThreadPoolExecutor
    from pipeline.retrieval import multi_query
    monkeypatch.setattr(multi_query, "generate_queries", lambda q: [q, "tuition expenses", "course fees"])
    p = RetrievalPipeline.__new__(RetrievalPipeline)
    p.planner = SimpleNamespace(plan=lambda *a: {"entities": {}, "retrieval_intent": "general"})
    p._should_speculate = lambda q: False
    p._scope_program_names = lambda scope: []
    p._eligible_results = lambda results, scope: results
    p.entity_retriever = None
    p._retrieve_dual_path = Mock(side_effect=lambda *a, **k: [chunk(a[0])])
    p.reranker = SimpleNamespace(rerank=lambda **kw: kw["results"])
    scope = SimpleNamespace(programme_id=None)
    with ContextThreadPoolExecutor(max_workers=2) as executor:
        p.executor = executor
        result = p._search_context("fees", user_role="student", academic_scope=scope, standalone=True)
    assert len(result["search"]["relevant"]) == 3
    calls = p._retrieve_dual_path.call_args_list
    assert len(calls) == 3
    for call in calls[1:]:
        assert call.kwargs["academic_scope"] is scope
        assert set(call.kwargs["allowed_roles"]) == {"public", "student"}


def test_complete_retrieval_path_with_all_features_enabled(monkeypatch):
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
    from pipeline.retrieval.context_builder import ContextBuilder
    from pipeline.retrieval.retriever import Retriever
    from pipeline.llm_context import ContextThreadPoolExecutor
    for name in ("MULTI_QUERY", "MMR", "COMPRESSION"):
        monkeypatch.setenv(f"AURA_{name}_ENABLED", "true")
    monkeypatch.setenv("AURA_MMR_LAMBDA", "0.3")
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    seen = []
    def model(prompt, **kwargs):
        text = prompt.to_string()
        seen.append(text)
        if "alternative search queries" in text:
            return AIMessage(content='["tuition charges", "course costs"]')
        assert "Select verbatim evidence" in text
        return AIMessage(content='{"0": [[1, 1]], "1": [[1, 1]]}')
    monkeypatch.setattr(AuraChatModel, "invoke", lambda self, prompt, *a, **kw: model(prompt, **kw))
    candidates = [{**chunk(name), "score": 1.0} for name in ("a", "duplicate", "diverse")]
    backend = Retriever.__new__(Retriever)
    backend.index = None
    backend.bm25 = SimpleNamespace(retrieve=Mock(return_value=candidates))
    backend.embed_query = Mock(return_value=[1, 0])
    backend.embed_documents = Mock(return_value=[[1, 0], [.999, .001], [.7, .7]])
    p = RetrievalPipeline.__new__(RetrievalPipeline)
    p.retriever = backend
    p.entity_retriever = None
    p.chunk_by_coordinate = {}
    p._should_speculate = lambda _: False
    p.planner = SimpleNamespace(plan=lambda *a: {"entities": {}, "top_k": 2})
    p.reranker = SimpleNamespace(rerank=lambda **kw: kw["results"])
    p.builder = ContextBuilder()
    with ContextThreadPoolExecutor(max_workers=2) as executor:
        p.executor = executor
        output = p.get_context("fees", user_role="public", standalone=True)
    assert [c["id"] for c in output["chunks"]] == ["a", "diverse"]
    assert "Fee is 100" in output["context"] and "Unrelated" not in output["context"]
    assert output["sources"] and output["citation_map"]
    assert len(seen) == 2  # One expansion and one batched compression call.
    assert backend.bm25.retrieve.call_count == 3
    for call in backend.bm25.retrieve.call_args_list:
        assert call.kwargs["metadata_filter"] == {"authorization": {"$in": ["public"]}}
