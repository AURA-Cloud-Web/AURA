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

WB acceptance, boundary fault injection, validator invalid-offset/dangling-edge/cycle cases, terminal-policy cases, constraint preservation, and exception fallback guard the specified mutation areas. A mutation framework was unavailable in the environment, so no claim of 18/18 temporary source mutations detected is made. The 300-query release evaluation still requires independent human annotation.
