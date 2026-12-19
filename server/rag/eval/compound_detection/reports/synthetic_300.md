# Node 5 controlled offline evaluation

Dataset: **300 generated template queries**, labeled by template class.
Slices: English and code-switched English/Hindi/Gujarati. This is a synthetic
development benchmark, not the independent human-annotated evaluation required
for a release accuracy claim.

| Metric | Node 5 | Legacy looks_compound |
| --- | ---: | ---: |
| Structure macro-F1 | 0.565 | n/a |
| Compound detection F1 | 0.791 | 0.400 |
| Clause-count over-split rate | 0.080 | 0.000 |
| Clause-count under-split rate | 0.153 | 0.493 |
| Constraint surface preservation | 1.000 | n/a |
| p95 Node 5 latency (ms) | 0.102 | n/a |
| LLM calls | 0 | n/a |

Exact clause-boundary F1 is not reported: this synthetic set records clause
counts, not independently annotated character offsets. Accuracy claims require a
separate held-out, human-annotated 300-query set.
