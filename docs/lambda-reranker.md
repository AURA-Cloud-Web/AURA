# BGE v2 M3 on AWS Lambda

The backend can invoke the private ONNX INT8 function through the AWS SDK. Render keeps its current Pinecone default. No reindexing is required.

## Enable in a test environment

1. Install the updated server requirements. Use a server-side AWS identity with only `lambda:InvokeFunction` on the target function ARN. Prefer temporary role credentials through the standard boto3 credential chain. Keep credentials out of Git and the frontend. The function execution role is separate from the caller.
2. Keep `PINECONE_API_KEY` configured for the existing fallback. Set these backend variables and restart the backend. The function name and region below are defaults.

```sh
RERANKER_MODE=lambda
BGE_LAMBDA_FUNCTION=aura-bge-reranker-v2-m3
BGE_LAMBDA_REGION=ap-southeast-2
```

3. Run a known public question. Check the retrieval diagnostics for `lambda_fallback_pinecone`, `lambda_unavailable` or `reranker_unavailable`. Compare expected sources and latency with Pinecone on the same questions before switching production. To roll back, restore `RERANKER_MODE=pinecone` and restart.

## Behavior

By default each subquestion sends its query and up to ten excerpts from the existing authorized candidate pool. Each excerpt fits 255 characters. Compact source labels leave room for body text, with a preference for distinctive query terms and evidence such as dates or durations. With the default settings the first nine candidates keep their places. The tenth slot can go to a stronger match from ranks 11–20 when its lexical relevance reaches 0.8 and beats the first ten on relevance or, for tied scores, body coverage. A tagged entity in slot ten stays in place. Only indices and scores are used from the response. The original passages stay available to answer generation. The function must return a results array with one unique zero-based index and a finite relevance_score between zero and one for every submitted passage.

After a successful Lambda call, the legacy reranker applies its boosts only to candidates with model scores. This also covers a late passage promoted into the shortlist. If both providers fail, all eligible candidates remain available for retrieval fallback.

### Tuning the Lambda input

| Backend setting | Default | Accepted range |
| --- | ---: | ---: |
| `BGE_LAMBDA_MAX_PASSAGES` | 10 | 10–20 |
| `BGE_LAMBDA_MAX_CHARS` | 255 | 255–1600 per passage |

Values outside the range are clamped and malformed values use defaults. With a larger budget the last flexible slot follows the same evidence rule until all 20 candidates fit. The function tokenizes each query and passage together and truncates the passage at the 512-token pair limit. Changing these settings needs a backend restart. Test latency before raising either value. The client still makes one Lambda request per subquestion.

Each process allows two simultaneous Lambda calls with no SDK retries. The caller waits up to six seconds, subject to the remaining chat budget. A timeout can still incur Lambda charges. Failure starts a 60-second Lambda cooldown. During cooldown or saturation the backend tries Pinecone directly. Backup calls have a separate worker pool and must fit within eight seconds total reranking time and the chat budget. If both providers are unavailable, AURA uses its existing retrieval fallback.

## Public passage evaluation

A paired experiment used the 76 distinct public questions in `folder_questions.csv` and `subfolder_questions.csv`. The input was the first 20 results from the dual-path retriever at 6f91028 (PR #87), with a generic plan, public authorization and the vector index disabled. Both variants invoked the same private Lambda. The comparison used the original client at 33310c3 and the revised client, reusing responses for unchanged payloads. A hit requires the labeled document and the normalized answer fragment in the same original chunk.

| Expected passage | Original | Revised |
| --- | ---: | ---: |
| First | 54 | 60 |
| Top three | 64 | 69 |
| Top five | 69 | 72 |
| Sent to Lambda | 73 | 75 |

Sixteen questions improved in rank and five declined. The MDes question fell from first to fourth, although the new first passage also states the two specializations. The academic integrity question still lacks its labeled source passage in the pool. A different policy copy contains the expected fragment.

The direct benchmark allowed cold calls to finish beyond the application deadline. Three original calls and two revised calls exceeded six seconds. The test measures raw model ordering on a development set used for tuning. It excludes the production planner, dense retrieval, downstream adjustments, fallback and answer generation.
