"""Evaluate approved route selection on existing labeled single-turn queries, with no inference."""

import json
import os
from pathlib import Path

from api.auth import Identity
from api.request_context import RequestContext

from eval.intent_planning.benchmark import examples
from pipeline.compound_detection import analyze_compound_query
from pipeline.execution_handoff import build_handoff
from pipeline.execution_handoff.authorization import request_scope
from pipeline.input_processing import process_input
from pipeline.intent_planning import build_plan
from pipeline.memory.context_selection import SelectionRequest, select_context
from pipeline.prechecks import PreCheckRequest, run_prechecks
from pipeline.understanding import ContextualUnderstandingEngine

EXPECTED_ROUTES = {"public_rag": "public_rag", "personal": "personal_tools", "timetable": "timetable_read"}


def evaluate():
    os.environ["AURA_NODE7_SEMANTIC"] = "false"
    identity = Identity("benchmark", "student")
    scope = request_scope(identity, RequestContext(identity, "student", None), "benchmark")
    rows = []
    for case, query, expected_intent, _ in examples():
        processed = process_input({"query": query})
        context = select_context(SelectionRequest(query=processed))
        policy = run_prechecks(PreCheckRequest(query, processed, identity=identity))
        compound = analyze_compound_query(processed, context, policy)
        understanding = ContextualUnderstandingEngine.exact_questions(query, compound, policy)
        plan = build_plan(
            understanding,
            processed_query=processed,
            selected_context=context,
            precheck_result=policy,
            compound_analysis=compound,
            role="student",
            safety="safe",
        )
        out = build_handoff(
            plan,
            plan_id=case,
            expected_scope=scope,
            current_scope=scope,
            identity=identity,
            compound=compound,
            policy=policy,
            raw_query=query,
        )
        operation = out.operations[0] if len(out.operations) == 1 else None
        expected = EXPECTED_ROUTES[expected_intent]
        route = operation.route if operation else None
        expected_status = "REQUIRES_CONFIRMATION" if expected_intent == "personal" else "READY_FOR_HANDOFF"
        status = operation.status.value if operation else out.terminal_status
        rows.append(
            {
                "id": case,
                "expected_route": expected,
                "expected_status": expected_status,
                "route": route,
                "status": status,
                "matched": route == expected and status == expected_status,
                "node7_route": plan.questions[0].route if len(plan.questions) == 1 else None,
                "node8_calls": out.llm_calls,
            }
        )
    correct = sum(row["matched"] for row in rows)
    return {
        "cases": len(rows),
        "correct": correct,
        "accuracy": correct / len(rows),
        "node8_calls": sum(row["node8_calls"] for row in rows),
        "rows": rows,
    }


if __name__ == "__main__":
    report = evaluate()
    print({key: value for key, value in report.items() if key != "rows"})
    Path(__file__).with_name("results.json").write_text(json.dumps(report, indent=2) + "\n")
