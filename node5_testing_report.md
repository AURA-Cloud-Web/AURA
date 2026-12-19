# AURA Node 5 testing report

## Acceptance and regressions

- WB01–WB80 acceptance data and checks: 80/80 pass.
- Node 5 suite: 236 passed.
- Node 2/3/4 regression command including Node 5: 392 passed.
- Node 5 coverage: 95% statement, 90% branch.
- MC/DC boundary acceptance cases M01–M06 use the production boundary gate.
- MC/DC decomposition validation cases M07–M12 use the production validation decision.
- Syntax compilation and diff whitespace check: passed.

## Controlled offline evaluation

The generated 300-query development set is in server/rag/eval/compound_detection/datasets/synthetic_300.jsonl. Results are in server/rag/eval/compound_detection/reports/synthetic_300.md.

| Metric | Node 5 | Legacy looks_compound |
| --- | ---: | ---: |
| Structure macro-F1 | 0.565 | n/a |
| Compound detection F1 | 0.791 | 0.400 |
| Clause-count over-split rate | 0.080 | 0.000 |
| Clause-count under-split rate | 0.153 | 0.493 |
| Constraint surface preservation | 1.000 | n/a |
| p95 latency | 0.102 ms | n/a |
| LLM calls | 0 | n/a |

This generated benchmark is a development check, not an independent human-annotated accuracy evaluation. It does not report exact boundary F1 because it has clause-count labels rather than character-offset annotations.

## Mutation checks and limitations

The Node 7 integration follow-up ran MUT01–MUT18 against isolated copies of the Node 5 source. All **18/18** were detected. Each focused assertion first passed against unchanged source and then failed against its designated mutation. Import errors and timeouts do not count as detections. WB79 now checks that removing a referenced constraint fails validation. The 300-query release evaluation still requires independent human annotation.

Run from `server/rag` with `../.venv/bin/python -m eval.compound_detection.mutations`.
