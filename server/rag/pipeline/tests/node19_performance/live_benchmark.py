"""Small opt-in benchmark through AURA's configured live inference providers."""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import statistics
import time
from collections import defaultdict
from pathlib import Path

from dotenv import dotenv_values
from pipeline.exceptions import RAGPipelineError
from pipeline.inference_router import InferenceRouter
from pipeline.model_call_budget import (
    ModelBudgetExceeded,
    budget_snapshot,
    model_call_budget,
)
from pipeline.performance.contracts import TokenUsage

CASES = (
    ("library", "09:00", "The library opens at 09:00 local time.", "When does the library open?"),
    ("credits", "3", "The example course EX101 carries 3 credits.", "How many credits does EX101 carry?"),
    ("term", "Autumn", "The example orientation occurs in the Autumn term.", "Which term has orientation?"),
)


def _configure(provider: str, values: dict) -> bool:
    prefix = provider.upper()
    key = values.get(f"{prefix}_API_KEY") or str(values.get(f"{prefix}_API_KEYS") or "").split(",")[0].strip()
    for name in ("GEMINI", "GROQ"):
        os.environ[f"{name}_API_KEY"] = key if name == prefix else ""
        os.environ[f"{name}_API_KEYS"] = ""
        if model := values.get(f"{name}_MODEL"):
            os.environ[f"{name}_MODEL"] = model
    os.environ["LLM_PROVIDER_ORDER"] = provider
    os.environ["LLM_USER_KEY_PLATFORM_FALLBACK"] = "false"
    return bool(key)


def _valid_value(case, text, expected):
    normalized = text.strip().strip('."`* ').casefold()
    if normalized == expected.casefold():
        return True
    forms = {
        "library": r"(?:(?:the )?library opens at )?0?9:00(?:\s*(?:a\.?m\.?|local time))?",
        "credits": r"(?:the (?:example )?course (?:ex101 )?carries )?3(?: credits?)?",
        "term": r"(?:(?:the (?:example )?orientation occurs in )?the )?autumn(?: term)?",
    }
    return bool(re.fullmatch(forms[case], normalized))


def _run(case, variant, timeout):
    name, expected, fact, question = case
    evidence = "\n".join([fact] * (12 if variant == "repeated" else 1))
    messages = [
        {"role": "system", "content": "Answer with only the value or term directly supported by the example evidence."},
        {"role": "user", "content": f"Example evidence:\n{evidence}\n\nQuestion: {question}"},
    ]
    start = time.monotonic()
    with model_call_budget(1, deadline=start + timeout):
        result = InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(
                messages=messages, max_tokens=96, temperature=0,
                extra_body={"aura_reasoning": "minimal", "aura_single_attempt": True},
            ),
            max_retries=1,
        )
        provider_ms = (time.monotonic() - start) * 1000
        text = result.choices[0].message.content or ""
        valid = _valid_value(name, text, expected)
        usage = TokenUsage.from_response(result)
        stats = budget_snapshot()
    return {
        "case": name, "variant": variant, "valid": valid,
        "model": result.model, "provider_ms": round(provider_ms, 2),
        "validated_ms": round((time.monotonic() - start) * 1000, 2),
        "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
        "attempts": stats["provider_attempts"],
    }


def _run_graph(case, variant, timeout):
    from types import SimpleNamespace

    from pipeline.aura_chat_graph import AuraChatGraph
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.tests.node17_execution_routing.test_live_graph_bridge import (
        handoff_state,
    )

    name, expected, fact, question = case
    state = handoff_state((question,))
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.generator = AnswerGenerator()
    graph.pipeline = SimpleNamespace(get_context=lambda *_args, **_kwargs: {
        "chunks": [{"id": "public-fixture", "metadata": {"title": "Public fixture"}}],
        "sources": [{"title": "Public fixture", "path": "fixture/public.md"}],
        "citation_map": {1: 0},
        "evidence_texts": {1: fact},
        "context": f'<context><doc id="1" title="Public fixture">{fact}</doc></context>',
    })
    started = time.monotonic()
    with model_call_budget(1, deadline=started + timeout):
        state = graph._n_public_rag(state, node17_dispatch=variant == "node17_graph")
        if state.get("result") is None:
            state = graph._n_generate(state)
        stats = budget_snapshot()
    result = state["result"]
    return {
        "case": name, "variant": variant,
        "valid": bool(re.search(r"(?<!\w)" + re.escape(expected) + r"(?!\w)", result["answer"], re.I))
        and bool(result.get("sources")) and result.get("status") == "passed",
        "node17_status": result.get("node17_status"),
        "validated_ms": round((time.monotonic() - started) * 1000, 2),
        "input_tokens": stats["input_tokens"], "output_tokens": stats["output_tokens"],
        "attempts": stats["provider_attempts"],
    }


def _error_fields(exc):
    statuses, classes = [], []
    while exc is not None:
        classes.append(type(exc).__name__)
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            statuses.append(status)
        exc = exc.__cause__
    return {"error_types": classes, "http_statuses": statuses}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--providers", nargs="+", choices=("groq", "gemini"), default=["groq", "gemini"])
    parser.add_argument("--pairs", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--timeout", type=int, choices=(25, 45), default=25)
    parser.add_argument("--graph", action="store_true", help="Compare both graph paths using synthetic retrieval.")
    args = parser.parse_args()
    os.environ["LLM_READ_TIMEOUT"] = str(args.timeout)
    values = {**dotenv_values(args.env_file), **os.environ}
    logging.disable(logging.CRITICAL)
    rows = defaultdict(list)
    for provider in dict.fromkeys(args.providers):
        InferenceRouter._reset_for_tests()
        if not _configure(provider, values):
            print(json.dumps({"provider": provider, "status": "no_configured_key"}), flush=True)
            continue
        for index, case in enumerate(CASES[:args.pairs]):
            variants = ("legacy_graph", "node17_graph") if args.graph else ("repeated", "compact")
            order = variants if index % 2 == 0 else variants[::-1]
            run = _run_graph if args.graph else _run
            try:
                for variant in order:
                    row = run(case, variant, args.timeout)
                    rows[(provider, variant)].append(row)
                    print(json.dumps({"provider": provider, **row}), flush=True)
            except (RAGPipelineError, ModelBudgetExceeded, IndexError, AttributeError) as exc:
                print(json.dumps({"provider": provider, "case": case[0], **_error_fields(exc)}), flush=True)
                break
    InferenceRouter._reset_for_tests()
    for (provider, variant), group in rows.items():
        latencies = sorted(row["validated_ms"] for row in group)
        print(json.dumps({
            "provider": provider, "variant": variant, "samples": len(group),
            "valid": sum(row["valid"] for row in group),
            "p50_ms": statistics.median(latencies),
            "sample_p95_ms": latencies[math.ceil(.95 * len(latencies)) - 1],
            "mean_input_tokens": statistics.mean(tokens)
            if (tokens := [r["input_tokens"] for r in group if r["input_tokens"] is not None]) else None,
        }), flush=True)


if __name__ == "__main__":
    main()
