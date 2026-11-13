"""Local evidence capture for the serial, public-guest launch evaluation only.

Hooks exist only around an evaluation turn and are always restored. No provider
request messages, headers, keys, exception details or reasoning are recorded.
"""

from contextlib import contextmanager, ExitStack
from functools import wraps
import inspect
import threading
import time
from unittest.mock import patch

_CAPTURE_LOCK = threading.Lock()
_SOURCE_FIELDS = ("title", "url", "path", "start_line", "end_line", "cluster")


def source_records(sources):
    return [{key: source[key] for key in _SOURCE_FIELDS if key in source}
            for source in sources if isinstance(source, dict)]


@contextmanager
def capture_turn(pacer=None):
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.inference_router import _Completions
    from pipeline.retrieval.context_builder import ContextBuilder
    from pipeline.retrieval import planned_retrieval

    evidence = {"retrieval_contexts": [], "retrieval_stages": [], "generation_contexts": [], "provider_calls": []}
    lock = threading.Lock()
    build = ContextBuilder.build
    generate = AnswerGenerator.generate
    create = _Completions.create
    retrieve = planned_retrieval.retrieve_planned
    build_signature = inspect.signature(build)
    generate_signature = inspect.signature(generate)

    @wraps(retrieve)
    def observed_retrieve(*args, **kwargs):
        result = retrieve(*args, **kwargs)
        with lock:
            evidence["retrieval_stages"].append({"candidates": result.get("retrieval_stages", {}),
                                                 "queries": result.get("retrieval_queries", []),
                                                 "degraded": result.get("degraded", []),
                                                 "abstention_reason": result.get("abstention_reason")})
        return result

    @wraps(build)
    def observed_build(*args, **kwargs):
        result = build(*args, **kwargs)
        bound = build_signature.bind(*args, **kwargs).arguments
        chunks = bound.get("chunks", [])
        snapshot = {"context": result.get("context", ""), "sources": source_records(result.get("sources") or []),
                    "citation_map": result.get("citation_map", {}),
                    "included_chunk_ids": [chunks[i].get("id") for i in result.get("included", [])]}
        with lock:
            evidence["retrieval_contexts"].append(snapshot)
        return result

    @wraps(generate)
    def observed_generate(*args, **kwargs):
        bound = generate_signature.bind(*args, **kwargs).arguments
        with lock:
            evidence["generation_contexts"].append({"query": bound.get("query"), "context": bound.get("context", "")})
        return generate(*args, **kwargs)

    @wraps(create)
    def observed_create(client, **kwargs):
        started = time.monotonic()
        call = {"provider": client._cand.provider.name, "model": client.model_for(kwargs.get("extra_body"))}
        try:
            if pacer:
                call["reserved_tokens"] = pacer.before_call(kwargs)
            result = create(client, **kwargs)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            call.update(error_type=type(exc).__name__, status=status if isinstance(status, int) else None)
            if type(exc).__name__ == "EvaluationBudgetExceeded":
                call["reservation_refusal"] = {"estimated_tokens": exc.estimated_tokens,
                                               "limit": exc.limit, "reason": exc.reason}
            raise
        else:
            call["status"] = 200
            usage = getattr(result, "usage", None)
            call["usage"] = {name: value for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                             if isinstance(value := getattr(usage, name, None), int)}
            return result
        finally:
            call["elapsed_seconds"] = round(time.monotonic() - started, 3)
            with lock:
                evidence["provider_calls"].append(call)

    with _CAPTURE_LOCK, ExitStack() as stack:
        stack.enter_context(patch.object(ContextBuilder, "build", observed_build))
        stack.enter_context(patch.object(AnswerGenerator, "generate", observed_generate))
        stack.enter_context(patch.object(_Completions, "create", observed_create))
        stack.enter_context(patch.object(planned_retrieval, "retrieve_planned", observed_retrieve))
        try:
            yield evidence
        finally:
            if pacer:
                evidence["pacing"] = {"reserved_tokens_total": pacer.reserved_tokens,
                                      "batch_reservation_limit": pacer.batch_tokens,
                                      "normal_window_reservation_target": pacer.tokens_per_minute,
                                      "single_request_reservation_limit": pacer.max_request_tokens,
                                      "note": "Conservative reservation heuristic, not billed tokens"}
