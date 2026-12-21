# Retrieval comparison: reranker outages, before the lambda_unavailable fix

Corpus `d4f9b250ab5d3cef` (deployed: `d4f9b250ab5d3cef`), 165 answerable questions (141 with specific gold passages) and 31 no-answer controls. Excluded: 3 fact_not_found_verbatim. 10 answerable questions took a direct route (course or faculty lookup) and have no search stages; rank metrics use the searched questions only.

Plan: one sub-query per question: the question itself, no folders or entities (planner bypassed). Reranker per mode: reranker_down = `lambda (simulated outage of Lambda and Pinecone)`, reranker_timeout = `lambda (simulated Lambda timeout, no time left for Pinecone)`.

## Where the evidence is lost

First stage at which the question's facts were no longer all present, per answerable question.

| Mode | reached_model | search | selection | rendering | direct_route_miss |
|---|---:|---:|---:|---:|---:|
| reranker_down | 139 | 10 | 16 | 0 | 0 |
| reranker_timeout | 114 | 11 | 40 | 0 | 0 |

## Reaches the model

| Mode | All facts | All facts (strict labels) | Any fact | Empty evidence, answerable | Empty evidence, no-answer controls | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| reranker_down | 84.2% | 86.5% | 90.9% | 1.8% | 64.5% | 1374 | 2331 |
| reranker_timeout | 69.1% | 75.9% | 70.3% | 26.7% | 100.0% | 1292 | 2500 |

## Candidate pool (search)

Full recall@k: every fact of the question has a gold passage in the first k fused candidates (pool capped at 30).

| Mode | Full recall@5 | @10 | @30 | Hit@5 | MRR | nDCG@10 |
|---|---:|---:|---:|---:|---:|---:|
| reranker_down | 74.8% | 81.9% | 91.0% | 84.5% | 0.755 | 0.690 |
| reranker_timeout | 74.8% | 81.9% | 91.0% | 84.5% | 0.755 | 0.690 |

## After scoring (reranked order)

| Mode | Full recall@5 | @10 | Hit@5 | MRR | nDCG@10 |
|---|---:|---:|---:|---:|---:|
| reranker_down | 79.3% | 83.2% | 89.0% | 0.787 | 0.711 |
| reranker_timeout | 79.3% | 83.2% | 89.0% | 0.787 | 0.711 |

## Lanes before fusion

| Mode | Lane | Full recall@30 | Full recall, whole lane |
|---|---:|---:|---:|
| reranker_down | lexical | 85.8% | 90.3% |
| reranker_down | dense | 86.5% | 87.7% |
| reranker_timeout | lexical | 85.8% | 90.3% |
| reranker_timeout | dense | 86.5% | 87.7% |

## Why gold passages were dropped at selection

For questions lost at selection: `abstained` means no passage at all reached the model, `displaced` means other passages did. Reasons are what the evidence filter logged for the gold passages; `not_in_drop_log` means a later step removed them (relative-score ratio, subject check, per-question cap or context assembly).

| Mode | Kind | Evidence-filter reasons |
|---|---:|---:|
| reranker_down | abstained: 1, displaced: 15 | no_word_match: 15, not_in_drop_log: 1 |
| reranker_timeout | abstained: 37, displaced: 3 | no_word_match: 39, not_in_drop_log: 1 |

## Run health

| Mode | Errors | Reranker status |
|---|---:|---:|
| reranker_down | 0 | direct_route: 10, reranker_cooldown: 181, reranker_unavailable: 5 |
| reranker_timeout | 0 | direct_route: 10, lambda_unavailable: 186 |
