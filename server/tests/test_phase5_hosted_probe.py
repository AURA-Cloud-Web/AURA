"""Exercise the full hosted runner with real SDKs and fake HTTP only."""
import json
import os
from pathlib import Path
import sys

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rag/eval"))
import phase5_probe as probe
from phase5_probe_hosted import run_hosted
from phase5_probe_limits import CHECKS, Ledger


def test_real_hosted_graph_and_sdks_need_only_the_approved_five_requests(monkeypatch, tmp_path):
    from pipeline.inference_router import InferenceRouter
    from pipeline.retrieval import planned_retrieval

    monkeypatch.setattr(os, "environ", os.environ.copy())
    for name, value in probe.settings().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PINECONE_API_KEY", "offline-hosted-key")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "index.pinecone.io")
    monkeypatch.setattr(planned_retrieval, "_rerank_retry_at", 0)
    ledger = Ledger(tmp_path / "ledger.json")
    for check in CHECKS:
        ledger.begin(check, "offline-candidate")
        if check != "groq_hosted":
            ledger.finish(check, True, "offline_fixture")
    metadata = json.loads((probe.ROOT / "server/rag/pipeline/vector_store/metadata.json").read_text(encoding="utf-8"))
    source = next(row for row in metadata if row.get("relative_path") == probe.SOURCE and "450" in row["text"])
    sent = []

    def wire(transport, request):
        payload = json.loads(request.content)
        sent.append(request.url.path)
        if request.url.path == "/embed":
            response = {"model": "llama-text-embed-v2", "vector_type": "dense", "data": [{"values": [.1] * 768}],
                        "usage": {"total_tokens": 10}}
        elif request.url.path == "/query":
            response = {"matches": [{"id": source["chunk_id"], "score": .9, "metadata": source}], "namespace": ""}
        elif request.url.path == "/rerank":
            response = {"model": "bge-reranker-v2-m3", "data": [
                {"index": i, "score": .99 if "450" in doc["text"] else .01}
                for i, doc in enumerate(payload["documents"])], "usage": {"rerank_units": 1}}
        else:
            assert request.url.host == "api.groq.com" and request.url.path.endswith("/chat/completions")
            content = (json.dumps({"intent": "public_rag", "safety": "safe", "sub_queries": [
                {"query": probe.QUESTION, "folders": ["infrastructure"], "entities": {}}]})
                if payload["model"] == "openai/gpt-oss-20b" else "The Resource Centre accommodates 450 users. [1]")
            response = {"id": "offline", "created": 0, "model": payload["model"], "object": "chat.completion",
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}
        return httpx.Response(200, request=request, json=response)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", wire)
    InferenceRouter._reset_for_tests()
    try:
        result = run_hosted(ledger, "offline-groq-key")
    finally:
        InferenceRouter._reset_for_tests()
    assert result["passed"], result
    assert len(sent) == 5
    assert len(ledger.data["attempts"]) == 2
    assert ledger.data["halted"] is None
    assert {row["kind"] for row in result["service_attempts"]} == {"embedding", "index_query", "rerank"}
    assert all(row["outcome"] == "http_200" for row in result["service_attempts"])
