"""One hosted retrieval check using existing fresh Actions secrets and wire caps."""
from contextlib import ExitStack
import json
import os
from urllib.parse import urlsplit
from unittest.mock import patch

import httpx

from phase5_probe_limits import HOSTS, NETWORK_ALLOWED, Ledger, ProbeStopped


def public_filter(value: dict) -> bool:
    if not isinstance(value, dict):
        return False
    labels = value.get("authorization")
    if isinstance(labels, dict) and labels.get("$in") == ["public"]:
        return True
    if "$and" in value:
        return any(public_filter(item) for item in value["$and"])
    if "$or" in value:
        return bool(value["$or"]) and all(public_filter(item) for item in value["$or"])
    return False


class HostedWireGuard:
    def __init__(self, ledger: Ledger, index_host: str, original):
        self.ledger, self.index_host, self.original = ledger, index_host, original

    def classify(self, request: httpx.Request) -> str:
        if request.method != "POST" or request.url.scheme != "https":
            raise ProbeStopped("unexpected_hosted_endpoint")
        payload = json.loads(request.content)
        if request.url.host == "api.pinecone.io" and request.url.path == "/embed":
            if (payload.get("model") != "llama-text-embed-v2" or len(payload.get("inputs", [])) != 1
                    or payload.get("parameters", {}).get("input_type") != "query"
                    or payload.get("parameters", {}).get("dimension") != 768):
                raise ProbeStopped("unapproved_embedding_request")
            return "embedding"
        if request.url.host == "api.pinecone.io" and request.url.path == "/rerank":
            if (payload.get("model") != "bge-reranker-v2-m3" or not 1 <= len(payload.get("documents", [])) <= 30
                    or payload.get("parameters", {}).get("truncate") != "END"):
                raise ProbeStopped("unapproved_rerank_request")
            return "rerank"
        if request.url.host == self.index_host and request.url.path == "/query":
            if (len(payload.get("vector", [])) != 768 or not public_filter(payload.get("filter"))
                    or not 1 <= payload.get("topK", 0) <= 50):
                raise ProbeStopped("unapproved_index_query")
            return "index_query"
        raise ProbeStopped("unexpected_hosted_endpoint")

    def handle(self, transport, request: httpx.Request) -> httpx.Response:
        if request.url.host in HOSTS.values():
            if not NETWORK_ALLOWED.get():
                raise ProbeStopped("completion_outside_budget_transport")
            return self.original(transport, request)
        try:
            kind = self.classify(request)
            with self.ledger.lock:
                attempts = self.ledger.data.setdefault("service_attempts", [])
                if (self.ledger.data["halted"] or self.ledger.data["checks"].get("groq_hosted", {}).get("status") != "running"
                        or any(a["kind"] == kind for a in attempts)):
                    raise ProbeStopped("hosted_request_budget_exhausted")
                attempts.append({"kind": kind, "outcome": "reserved_before_dispatch"})
                index = len(attempts) - 1
                self.ledger.save()
            token = NETWORK_ALLOWED.set(True)
            try:
                response = self.original(transport, request)
            finally:
                NETWORK_ALLOWED.reset(token)
            with self.ledger.lock:
                attempts[index]["outcome"] = f"http_{response.status_code}"
                if not 200 <= response.status_code < 300:
                    self.ledger.data["halted"] = "hosted_service_failure"
                self.ledger.save()
            return response
        except Exception:
            with self.ledger.lock:
                self.ledger.data["halted"] = self.ledger.data["halted"] or "hosted_request_blocked_or_failed"
                self.ledger.save()
            raise


def run_hosted(ledger: Ledger, key: str) -> dict:
    import pinecone
    from pinecone import RetryConfig
    from pipeline.retrieval import planned_retrieval
    from pipeline.retrieval.artifacts import require_bundle
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
    from phase5_probe import run_fixed
    api_key, host = os.getenv("PINECONE_API_KEY"), os.getenv("PINECONE_INDEX_HOST", "")
    hostname = urlsplit(host if "://" in host else "https://" + host).hostname
    if not api_key or not hostname or not hostname.endswith(".pinecone.io"):
        raise ProbeStopped("missing_fresh_hosted_credentials")
    manifest = require_bundle()
    os.environ.update({"PINECONE_INDEX": "aura", "PINECONE_NAMESPACE": "", "EMBEDDING_PROVIDER": "pinecone",
                       "PINECONE_EMBED_MODEL": "llama-text-embed-v2", "PINECONE_EMBED_DIMENSION": "768",
                       "RERANKER_MODE": "pinecone", "AURA_COMPACT_BM25": "true", "AURA_SHARE_RETRIEVAL_METADATA": "true"})
    factory, clients = pinecone.Pinecone, []
    def no_retries(**kwargs):
        kwargs["retry_config"] = RetryConfig(max_retries=0)
        client = factory(**kwargs)
        clients.append(client)
        return client
    guard = HostedWireGuard(ledger, hostname, httpx.HTTPTransport.handle_request)
    pipeline = None
    try:
        with ExitStack() as stack:
            # Keep this fixed-budget probe limited to query traffic.
            stack.enter_context(patch.dict(os.environ, {"AURA_CHECK_INDEX_SIZE": "0"}))
            stack.enter_context(patch.object(pinecone, "Pinecone", no_retries))
            stack.enter_context(patch.object(planned_retrieval, "_pinecone_client", None))
            stack.enter_context(patch.object(planned_retrieval, "_rerank_retry_at", 0.0))
            stack.enter_context(patch.object(httpx.HTTPTransport, "handle_request", lambda t, r: guard.handle(t, r)))
            pipeline = RetrievalPipeline()
            if pipeline.retriever.index is None or ledger.data["halted"]:
                raise ProbeStopped("hosted_pipeline_not_ready")
            result = run_fixed("groq_hosted", ledger, key, hosted_pipeline=pipeline)
    finally:
        if pipeline is not None:
            pipeline.executor.shutdown(wait=True)
            if getattr(pipeline, "_multi_pool", None):
                pipeline._multi_pool.shutdown(wait=True)
            if pipeline.retriever.index is not None:
                pipeline.retriever.index._index.close()
        for client in clients:
            client.close()
    service = ledger.data.get("service_attempts", [])
    kinds = {a["kind"] for a in service if a["outcome"] == "http_200"}
    evidence = result["retrieval_evidence"]
    dense = any(q.get("dense") for q in (evidence.get("retrieval_stages") or {}).get("queries", []))
    if kinds != {"embedding", "index_query", "rerank"} or evidence.get("degraded") or not dense or ledger.data["halted"]:
        result.update(passed=False, reason="hosted_integration_incomplete_or_degraded")
    result["service_attempts"] = service
    result["manifest_sha256"] = manifest["sha256"]
    result["corpus_version"] = manifest.get("corpus_version")
    return result
