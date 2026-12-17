# AURA Node 4 — Test Report

## Scope

Added the Node 4 white-box, privacy, polarity, calendar-boundary, pending-task, fault-injection, and Node 2/3 entry-point tests under `server/rag/pipeline/tests/node4_prechecks/`. The test cases cover WB01–WB80 and pending-task MC/DC cases M01–M07. Existing tests in `test_precheck_engine.py` remain part of the focused run.

The testing pass exposed and fixed three implementation issues: Gujarati negation and contrastive target polarity in Node 2, calendar read and date/time classification in Node 4, and failing closed at chat entry when a deterministic precheck cannot validate an action.

## Results

- Focused Node 4, Node 2/3, and calendar regression run: **228 passed**.
- Node 4 package coverage: **99% statement, 96% branch**.
- Pending-task eligibility MC/DC combinations: **7/7 covered**.
- Temporary mutation checks: **11/11 detected**, covering owner, thread, expiry, revision, negation, privacy, conditional instructions, degraded evidence, calendar validation failure, task-store failure, and result enum validation.
- `py_compile` and `git diff --check`: passed.
- Node 4 contract reports **0 LLM calls**; entry-point tests confirm blocked or failed prechecks do not invoke the graph.

These measurements cover the specified white-box and regression cases; they do not measure accuracy on an independently annotated production query set.

## Commands

Run the focused and regression suite from the repository root:

```bash
cd /Users/meetvirugama/AURA/server/rag
../.venv/bin/python -m pytest -q \
  pipeline/tests/node4_prechecks \
  pipeline/tests/test_precheck_engine.py \
  pipeline/tests/test_personal_tools_routing.py \
  pipeline/tests/test_calendar_phase2_planner.py \
  pipeline/tests/test_calendar_phase2_integration.py \
  pipeline/tests/test_phase3_context.py \
  pipeline/tests/test_input_processing.py \
  pipeline/tests/test_input_processing_v22.py
```

Regenerate coverage from `server/rag`:

```bash
COVERAGE_FILE=/tmp/aura-node4.coverage ../.venv/bin/python -m pytest -q \
  pipeline/tests/node4_prechecks pipeline/tests/test_precheck_engine.py \
  --cov=pipeline.prechecks --cov-branch --cov-report=term-missing \
  --cov-report=html:../../node4_coverage_html \
  --cov-report=json:../../node4_coverage.json
```

Coverage artifacts are saved as `node4_coverage.json` and `node4_coverage_html/index.html` at the repository root.
