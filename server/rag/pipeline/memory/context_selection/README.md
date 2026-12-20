# Node 3 — Context Selection

`ContextSelector` is a zero-LLM component that selects a bounded subset of one thread's history and summary before query understanding, planning, and answer generation. It uses structural anchors for required context, then IDF-weighted lexical overlap for optional candidates. Recency breaks score ties; it cannot admit an irrelevant exchange by itself.

## Contract and trust

- Pass a raw query string or a Node 2 `ProcessedQuery`, chronological client history, optional summary, verified academic scope, and the budget available for context.
- Plain client history and summaries are retained as **unverified hints**. They can support a reference, but their trust status is visible and prompt text receives an unverified-context marker. They never establish identity, permissions, or authorization.
- An optional HMAC envelope binds history or summary content to user ID, thread ID, sequence, revision, and key ID. Configure `AURA_CONTEXT_SIGNING_KEY` and `AURA_CONTEXT_SIGNING_KEY_ID` on the server. Never place the secret in a client bundle.
- Server-held history is accepted only when the internal caller marks it server-held and the user/thread checkpoint matches. Academic scope is used only when the caller marks it server-verified; only allowlisted academic fields are surfaced.
- Missing or withheld antecedents produce an explicit gap. The selector does not substitute an unrelated older turn.

## Selection and budget

Required corrections, ordered-list references, local follow-ups, and prior-answer transformations are anchored first. Optional exchanges and summary entries use normalized IDF overlap with entity aliases. Selected turns return in chronological order. A bounded packer admits required evidence first, then supporting and optional context; oversized candidates get one meaningful excerpt attempt with a truncation marker.

The default demand caps are 300 tokens for self-contained queries, 900 for local follow-ups/corrections, 1,800 for long-range/ordinal references, and 3,000 for transformations. The effective budget is the lower of the demand cap and the caller's available budget. Counts use a conservative four-characters-per-token estimate; `actual_tokens` remains `None` unless a deployed tokenizer is explicitly integrated.

Set `AURA_NODE3_RELEVANCE_THRESHOLD` to tune optional-context admission. Per-demand token caps can be overridden with `AURA_NODE3_CAP_SELF_CONTAINED`, `AURA_NODE3_CAP_LOCAL_FOLLOW_UP`, `AURA_NODE3_CAP_CORRECTION`, `AURA_NODE3_CAP_LONG_RANGE_REFERENCE`, `AURA_NODE3_CAP_ORDINAL_REFERENCE`, `AURA_NODE3_CAP_TRANSFORMATION`, and `AURA_NODE3_CAP_UNCERTAIN`.

## Running tests

From the repository root:

```bash
PYTHONPATH=server/rag server/.venv/bin/python -m pytest server/rag/pipeline/memory/context_selection/tests -q
```

The chat graph computes `selected_context` once before graph execution and sends only its selected history/summary to LLM-based context understanding, planning, classification, and generation. The unfiltered history remains available to deterministic privacy and pending-action checks.

Compare the six hand-annotated offline scenarios with the current last-six-message window:

```bash
PYTHONPATH=server/rag server/.venv/bin/python server/rag/eval/query_understanding/context_selection_eval.py
```

This is a smoke evaluation only. Its report and detailed per-case results are saved under `server/rag/eval/query_understanding/reports/` and `results/`.
