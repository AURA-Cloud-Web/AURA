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

Each subquestion sends its query and up to ten excerpts from the existing authorized candidate pool. Each excerpt fits 270 characters and favors a window containing distinctive query terms. Only indices and scores are used from the response. The original passages stay available to answer generation. The function must return a results array with one unique zero-based index and a finite relevance_score between zero and one for every submitted passage.

Each process allows two simultaneous Lambda calls with no SDK retries. The caller waits up to six seconds, subject to the remaining chat budget. A timeout can still incur Lambda charges. Failure starts a 60-second Lambda cooldown. During cooldown or saturation the backend tries Pinecone directly. Backup calls have a separate worker pool and must fit within eight seconds total reranking time and the chat budget. If both providers are unavailable, AURA uses its existing retrieval fallback.
