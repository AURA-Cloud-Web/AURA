"""Local model evaluation of Node 7's semantic classifier on pre-existing labels."""

import argparse
import csv
import json
import subprocess
from pathlib import Path

from eval.calendar_normalization_eval import EVAL_DATASET
from pipeline.intent_planning import Intent
from pipeline.intent_planning.semantic import classify
from pipeline.model_call_budget import consume_call, model_call_budget

EVAL = Path(__file__).resolve().parents[1]


def examples():
    # Use only source categories with a direct domain mapping. These questions
    # already have university document sources, hence public_rag.
    mapping = {
        "Program": "program",
        "Placements": "placements",
        "Faculty": "faculty",
        "Scholarships": "scholarships",
        "Alumni": "alumni",
        "Policy": "regulations",
    }
    with (EVAL / "representative_dataset.csv").open() as file:
        for index, row in enumerate(csv.DictReader(file), 1):
            if row["Category"] in mapping:
                yield str(index), row["Question"], "public_rag", mapping[row["Category"]]
    changes = {
        "SCHEDULE_STUDY_SESSION",
        "CREATE_REMINDER",
        "RESCHEDULE_EVENT",
        "CANCEL_EVENT",
        "CONNECT_CALENDAR",
        "SYNC_TIMETABLE",
        "UNSYNC_TIMETABLE",
    }
    for case in EVAL_DATASET:
        if case.expected_kind != "intent" or case.history or case.active_task_summary:
            continue
        if case.expected_intent in changes:
            yield case.case_id, case.query, "personal", "calendar"
        elif case.expected_intent in {"GET_MY_SCHEDULE", "GET_NEXT_CLASS"}:
            yield case.case_id, case.query, "timetable", "timetable"


def macro_f1(rows, axis):
    labels = sorted({r[axis] for r in rows})
    scores = []
    for label in labels:
        true = {r["id"] for r in rows if r[axis] == label}
        predicted = {r["id"] for r in rows if label in r["predicted_" + axis]}
        scores.append(2 * len(true & predicted) / (len(true) + len(predicted)))
    return round(sum(scores) / len(scores), 4)


def hybrid(text, complete):
    from pipeline.compound_detection import analyze_compound_query
    from pipeline.input_processing import process_input
    from pipeline.intent_planning import build_plan
    from pipeline.memory.context_selection import SelectionRequest, select_context
    from pipeline.prechecks import PreCheckRequest, run_prechecks
    from pipeline.understanding import ContextualUnderstandingEngine

    processed = process_input({"query": text})
    ctx = select_context(SelectionRequest(query=processed))
    policy = run_prechecks(
        PreCheckRequest(text, processed, identity={"role": "student", "erp_id": "fixture"})
    )
    compound = analyze_compound_query(processed, ctx, policy)
    u = ContextualUnderstandingEngine.exact_questions(text, compound, policy)
    plan = build_plan(
        u,
        processed_query=processed,
        selected_context=ctx,
        precheck_result=policy,
        compound_analysis=compound,
        role="student",
        safety="safe",
        complete=complete,
    )
    # Score classification even when an operation still needs confirmation or arguments.
    return (
        {"Q1": plan.questions[0]} if len(plan.questions) == 1 else {},
        plan.classification_source,
        plan.llm_calls,
        plan.reason_codes,
    )


def score_row(case, intent, domain, source, prediction):
    resolved = prediction is not None and prediction.intent != Intent.UNKNOWN
    return {
        "id": case,
        "intent": intent,
        "domain": domain,
        "source": source,
        "predicted_intent": [prediction.intent] if resolved else [],
        "predicted_domain": prediction.domains if resolved else [],
    }


def run(worker, size, use_rules):
    def complete(messages):
        consume_call()
        print(json.dumps(messages), file=worker.stdin, flush=True)
        result = worker.stdout.readline()
        return json.loads(result)

    dataset = list(examples())
    rows, attempts = [], 0
    for index in range(0, len(dataset), size):
        batch = dataset[index : index + size]
        questions = {f"Q{i}": {"text": row[1]} for i, row in enumerate(batch, 1)}
        with model_call_budget(6):
            result, source, count, errors = (
                hybrid(batch[0][1], complete) if use_rules else classify(questions, complete=complete)
            )
        attempts += count
        if errors and errors[0] == "provider_unavailable":
            raise SystemExit(f"Incomplete evaluation after {attempts} attempts: {errors[0]}")
        for key, (case, _, intent, domain) in zip(questions, batch):
            rows.append(score_row(case, intent, domain, source, result.get(key)))
    metrics = {
        "batch_size": size,
        "model": "Qwen/Qwen2.5-0.5B-Instruct",
        "abstentions": sum(not r["predicted_intent"] for r in rows),
        "cases": len(rows),
        "attempts": attempts,
        "intent_macro_f1": macro_f1(rows, "intent"),
        "domain_macro_f1": macro_f1(rows, "domain"),
    }
    print(metrics)
    Path(__file__).with_name("results_hybrid.json" if use_rules else f"results_{size}.json").write_text(
        json.dumps(dict(**metrics, rows=rows), indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights")
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--hybrid", action="store_true")
    parser.add_argument("--worker-python", default="python3", help="Python with PyTorch and Transformers")
    args = parser.parse_args()
    if args.batch_size < 1 or (args.hybrid and args.batch_size != 1):
        parser.error("Use a positive batch size and one turn per hybrid request.")
    with subprocess.Popen(
        [args.worker_python, str(Path(__file__).with_name("local_model.py")), args.weights],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as worker:
        run(worker, args.batch_size, args.hybrid)
