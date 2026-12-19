# Node 3 — Offline Context Selection Comparison

Cases: **6** · selector calls: **0 LLM**

This is a small hand-annotated smoke evaluation, not a production quality estimate.

| Strategy | Precision | Recall | F1 | TP | FP | FN |
|---|---:|---:|---:|---:|---:|---:|
| Structural anchors + IDF selector | 100.0% | 100.0% | 100.0% | 8 | 0 | 0 |
| Last six messages | 18.2% | 50.0% | 26.7% | 4 | 18 | 4 |

Selector F1 difference: **+73.3%**

See the JSON file for per-case selected indices and unresolved reference diagnostics.
