"""Compare answer prompts while keeping the saved public retrieval context fixed."""

import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import time
from unittest.mock import patch

from answer_quality import consistency, is_abstention
from launch_evidence import capture_turn
from phase5_programme_pilot import GroqModelPacer
from pipeline.generation import answer_generator
from pipeline.inference_router import _Completions


REFERENCE_SHA = "ce5d92aef13e8ff3285dd688bf3500f532c0a909"
FIXTURE_SHA = "09e26d15c8a33f69216eaf167e1f62f6e3877f61caab59e9dbbed3099b0f4803"
CASES = {
    "single-06": 3,  # ICT foundation credits mixed with other programmes
    "single-03": 3,  # Two different airport travel estimates
    "single-26": 3,  # An unsupported premise and no answer
    "single-09": 1,  # ICT social sciences course with and without a course code
    "single-01": 1,  # Institutional vision
}
RESULT = Path("answer-stability.json")


def frozen_cases(reference):
    cases = {}
    for group in CASES:
        rows = sorted(
            (row for row in reference["records"] if row["group"] == group),
            key=lambda row: row["repeat"],
        )
        assert [row["repeat"] for row in rows] == [0, 1, 2]
        assert all(row["turn"] == 0 for row in rows)
        contexts = [row["evidence"]["generation_contexts"] for row in rows]
        assert all(len(generation) == 1 for generation in contexts)
        cases[group] = (contexts[0][0], rows)
    return cases


def run(reference, candidate_source):
    assert reference["implementation"] == REFERENCE_SHA
    assert reference["fixture_sha256"] == FIXTURE_SHA
    assert reference["complete"] and reference["completed_chat_turns"] == 180
    assert reference["model"] == os.environ["GROQ_MODEL"]
    spec = spec_from_file_location("pipeline.generation.candidate_answer_generator", candidate_source)
    candidate = module_from_spec(spec)
    spec.loader.exec_module(candidate)
    assert candidate.SYSTEM_PROMPT != answer_generator.SYSTEM_PROMPT
    arms = {"baseline": answer_generator, "candidate": candidate}
    cases = frozen_cases(reference)
    schedule = [
        (group, repeat, arm)
        for repeat in range(max(CASES.values()))
        for group, repeats in CASES.items()
        if repeat < repeats
        for arm in (arms if repeat % 2 == 0 else reversed(arms))
    ]
    schedule.extend(("single-06", repeat, "isolated-evidence") for repeat in range(3))
    generators = {arm: module.AnswerGenerator() for arm, module in arms.items()}
    pacer = GroqModelPacer()
    create = pacer.wrap(_Completions.create)
    report = {
        "reference": REFERENCE_SHA,
        "fixture_sha256": FIXTURE_SHA,
        "candidate": os.environ["CANDIDATE_SHA"],
        "rows": [],
        "agreement": {},
        "complete": False,
    }
    for group, repeat, arm in schedule:
        generation, originals = cases[group]
        context = generation["context"]
        generator = generators["baseline" if arm == "isolated-evidence" else arm]
        if arm == "isolated-evidence":
            docs = re.findall(r"<doc\b[^>]*>.*?</doc>", context, flags=re.S)
            matching = [doc for doc in docs if 'title="Academic Requirements for the B.Tech (ICT) Program"' in doc
                        and "90 foundation" in doc]
            assert len(matching) == 1
            context = "<context>\n" + matching[0] + "\n</context>"
        provider_summary = []

        def record(client, **kwargs):
            response = create(client, **kwargs)
            message = response.choices[0].message.content or ""
            visible = re.sub(r"<think>.*?</think>", "", message, flags=re.S).strip()
            provider_summary.append({
                "has_answer": bool(visible),
                "abstained": is_abstention(visible),
                "citation_ids": sorted(answer_generator._extract_inline_cited_ids(visible)),
            })
            return response

        started = time.monotonic()
        with patch.object(_Completions, "create", record), capture_turn(pacer) as evidence:
            answer = generator.generate(generation["query"], context, None)
        calls = evidence["provider_calls"]
        report["rows"].append({
            "group": group,
            "repeat": repeat,
            "arm": arm,
            "context_sha256": hashlib.sha256(context.encode()).hexdigest(),
            "original_answer": originals[repeat]["answer"],
            "answer": answer_generator.strip_sources_marker(answer),
            "provider_summary": provider_summary,
            "citation_ids": sorted(answer_generator.extract_cited_ids(answer)),
            "provider_calls": calls,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        })
        RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        assert len(calls) == 1 and calls[0]["status"] == 200 and provider_summary[0]["has_answer"]
        assert answer and answer != answer_generator.SOFT_FAILURE_ANSWER
        print(f"{group} repeat {repeat} {arm} completed", flush=True)
    for group, repeats in CASES.items():
        if repeats > 1:
            report["agreement"][group] = {
                arm: consistency([row["answer"] for row in report["rows"]
                                  if row["group"] == group and row["arm"] == arm])
                for arm in arms
            }
    report["complete"] = True
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    reference = json.loads(Path("frozen/baseline.json").read_text(encoding="utf-8"))
    run(reference, "candidate/server/rag/pipeline/generation/answer_generator.py")
