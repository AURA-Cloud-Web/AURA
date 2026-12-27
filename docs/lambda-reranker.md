# GTE ModernBERT on AWS Lambda

The backend can invoke the private ONNX INT8 function through the AWS SDK. `render.yaml` sets `RERANKER_MODE=lambda` for production, with Pinecone as the fallback. The Docker image default stays `pinecone`. No reindexing is required.

## Enable in a test environment

1. Install the updated server requirements. Use a server-side AWS identity with only `lambda:InvokeFunction` on the target function ARN. Prefer temporary role credentials through the standard boto3 credential chain. Keep credentials out of Git and the frontend. The function execution role is separate from the caller.
2. Keep `PINECONE_API_KEY` configured for the existing fallback. Set these backend variables and restart the backend. The function name and region below are defaults.

```sh
RERANKER_MODE=lambda
AURA_GTE_EVIDENCE_RESCUE=true
BGE_LAMBDA_FUNCTION=aura-bge-reranker-v2-m3
BGE_LAMBDA_REGION=ap-southeast-2
```

3. Run a known public question. Check the retrieval diagnostics for `lambda_fallback_pinecone`, `lambda_unavailable` or `reranker_unavailable`. Compare expected sources and latency with Pinecone on the same questions before switching production. To roll back, restore `RERANKER_MODE=pinecone` and restart.

## Behavior

By default each subquestion sends its query and up to ten excerpts from the existing authorized candidate pool. Each excerpt fits 400 characters. Compact source labels leave room for body text, with a preference for distinctive query terms and evidence such as dates or durations. The function name and BGE-prefixed environment variables are retained for compatibility. Only indices and scores are used from the response. The original passages stay available to answer generation. The function must return a results array with one unique zero-based index and a finite relevance_score between zero and one for every submitted passage.

Planned retrieval keeps GTE order when a compatible score reaches `AURA_GTE_PROMOTION_SCORE` (default 0.88). Year, course, subject, access and relevance checks still apply. Weaker groups use lexical selection. The cutoff is a compromise: earlier unsupported probes reached 0.886 and some unanswerable questions score above 0.90.

The legacy reranker only compares hits from the scored shortlist on successful inference. If both providers fail, all eligible candidates remain available for retrieval fallback.

### Tuning the Lambda input

| Backend setting | Default | Accepted range |
| --- | ---: | ---: |
| `BGE_LAMBDA_MAX_PASSAGES` | 10 | 10–20 |
| `BGE_LAMBDA_MAX_CHARS` | 400 | 255–1600 per passage |

The defaults were chosen on 1,000 answerable and 61 unanswerable questions written for this corpus, with one self-contained question per search. "Let through" counts unanswerable questions that received any passage.

| Passages × characters | Cutoff | Rescue | Answer in context | Empty | Let through |
| --- | ---: | --- | ---: | ---: | ---: |
| 20 × 255 | 0.90 | off | 68.5% | 28.9% | 4 |
| 10 × 400 | 0.90 | off | 68.8% | 28.5% | 4 |
| 10 × 400 | 0.90 | on | 76.8% | 18.6% | 5 |
| 10 × 400 | 0.88 | on | 83.3% | 11.9% | 5 |
| 10 × 400 | 0.87 | on | 85.0% | 9.8% | 8 |

Median Lambda time was 2.6 s at 10 × 400 and 3.7 s at 20 × 255, from a development machine. The cutoff was chosen on these same questions, so expect somewhat lower results on new ones. Retest the cutoff whenever the input size changes. Pinecone reranking was not run on this set.

#### Recommended settings

```sh
BGE_LAMBDA_MAX_PASSAGES=20
BGE_LAMBDA_MAX_CHARS=400
AURA_GTE_PARALLEL=true
AURA_GTE_PROMOTION_SCORE=0.88
AURA_GTE_LOOSE_SCORE=0.83
AURA_GTE_EVIDENCE_RESCUE=true
```

A question left with no passages keeps the GTE ones when the best scores at least `AURA_GTE_LOOSE_SCORE`, with a note telling the answer model that they only loosely match. In Lambda mode, a question that names an outside degree or branch (MBA, aerospace) or a DAU site in another city only uses passages that name it too.

Settings were fixed on half of the questions and checked on the other half. Saved live Lambda scores were replayed through the real filter. "No warning" counts unanswerable questions that received passages without the loose-match note.

| Half | Answerable | Answer in context | Empty | Unanswerable let through | No warning |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tuning | 498 | 91.8% | 4.0% | 24 / 75 | 8 |
| Held out | 502 | 92.6% | 2.4% | 11 / 76 | 2 |

The two tables above used a loose score of 0.84. It was lowered to 0.83 after a test with one student-style question per chunk, replaying saved search and reranker results without the planner. Batch 5 helped choose the value; batch 3 did not.

| Questions | Right passage reached the model, 0.84 → 0.83 | No passages, 0.84 → 0.83 |
| --- | ---: | ---: |
| Batch 5 (861) | 764 → 770 | 15 → 9 |
| Batch 3 (849) | 736 → 741 | 20 → 12 |
| Unanswerable (160) | – | 132 → 126 |

All 6 extra unanswerable questions carry the loose-match note. At 0.82 about as many more unanswerable questions get through as answers are recovered.

The split calls took 3.1 s at the median and 4.3 s at the 95th percentile, and 7 of 1,151 passed six seconds. This measures whether the evidence reaches the answer model, not whether the final answer is correct.

Keep 10 passages when parallel scoring is off: a single 20 × 400 call passed six seconds on 23 of 166 questions.

Values outside the range are clamped and malformed values use defaults. With a smaller budget the last flexible slot follows the same evidence rule until all 20 candidates fit. The function tokenizes each query and passage together and truncates the passage at the 512-token pair limit. Changing these settings needs a backend restart. Test latency before raising either value. By default the client makes one Lambda request per subquestion.

Each process allows two simultaneous Lambda calls with no SDK retries. A question can have three parts, so one part may have to wait for a free call. It waits while 4.5 seconds would still be left for the call (3.5 seconds with the full eight), and at least 0.25 seconds, before it tries Pinecone. That wait counts against its deadline. The caller waits up to eight seconds, subject to the remaining chat budget. A timeout can still incur Lambda charges. Two consecutive failures start a 60-second Lambda cooldown, and any success resets the count. During cooldown or saturation the backend tries Pinecone directly. A Pinecone cooldown pauses only the backup, so Lambda keeps serving requests. Backup calls have a separate worker pool and must fit within ten seconds total reranking time and the chat budget. If both providers are unavailable, AURA uses its existing retrieval fallback.

### Optional parallel scoring

Set `AURA_GTE_PARALLEL=true` in a test backend to split a full 20-passage request into two concurrent invocations. Smaller pools keep one invocation. The current INT8 handler sorts by length and scores groups of four. Sending the shortest 12 and longest 8 together preserves those groups. The client validates both responses and restores original indices before ranking. A failure on either side triggers the existing whole-query fallback. To roll back, unset the flag and restart.

This doubles invocation count for full pools. A second execution environment may start cold even with scheduled warm-ups. Each backend process permits two concurrent reranking jobs, so up to four Lambda invocations can overlap per process. Check total concurrency across workers before enabling. Billed duration depends on both invocations.

For a paired check from the backend, run this in `server/rag` with the retrieval bundle available and AWS access configured.

```sh
PYTHONPATH=..:. python -m eval.benchmark_gte_latency --live --questions 20
```

This makes up to 60 billed invocations using public fixtures only. It compares both modes directly, bypassing planner, fallback and generation. It reports errors separately from successful latency percentiles. Count errors as misses against the eight-second limit. Require identical scores and measure cold starts before any rollout. Backend timing logs include passage count, mode, SDK completion status and elapsed milliseconds. The SDK can finish after the caller has timed out.

## Historical BGE evaluation before the GTE migration

A paired experiment used the 76 distinct public questions in `folder_questions.csv` and `subfolder_questions.csv`. The input was the first 20 results from the dual-path retriever at 6f91028 (PR #87), with a generic plan, public authorization and the vector index disabled. Both variants invoked the same private Lambda. The comparison used the original client at 33310c3 and the revised client, reusing responses for unchanged payloads. A hit requires the labeled document and the normalized answer fragment in the same original chunk.

| Expected passage | Original | Revised |
| --- | ---: | ---: |
| First | 54 | 60 |
| Top three | 64 | 69 |
| Top five | 69 | 72 |
| Sent to Lambda | 73 | 75 |

Sixteen questions improved in rank and five declined. The MDes question fell from first to fourth, although the new first passage also states the two specializations. The academic integrity question still lacks its labeled source passage in the pool. A different policy copy contains the expected fragment.

The direct benchmark allowed cold calls to finish beyond the application deadline. Three original calls and two revised calls exceeded six seconds. The test measures raw model ordering on a development set used for tuning. It excludes the production planner, dense retrieval, downstream adjustments, fallback and answer generation.
