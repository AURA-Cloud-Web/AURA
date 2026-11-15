# Hosted check failure: source-year provenance

The hosted check failed on answer quality, not provider access, quota, citations
or retrieval fallback. It used two Groq calls, one embedding, one public-filtered
index query and one rerank; all returned HTTP 200. Dense candidates were present,
the expected Resource Centre was cited, and retrieval had no degradation.

The raw answer reports the 450-user Resource Centre description and about 300
users in the faculty handbook. Both numbers exist in the selected evidence.
The guard flagged the added year **2026**, which appears in source metadata but
not in those cited document bodies. It retained the answer and added the
unsupported-figure/date caution as designed. The check requires no caution and
therefore remains failed. Do not weaken that criterion to obtain a passing run.

## Offline reproduction

Using the saved hosted result's four selected chunk IDs and the verified local
metadata bundle, rebuild context with `ContextBuilder.build(..., widen=True,
n_questions=1)`. Evaluate the saved raw answer against `document_bodies(context,
{1, 2, 3})` using the existing figure/date/amount helpers. No provider or local
model is used. Sockets, dotenv and local ML imports were blocked.

Observed output:

```json
{
  "unsupported_numbers": ["2026"],
  "unsupported_dates": false,
  "unsupported_amounts": false,
  "evidence_has_450": true,
  "evidence_has_300": true,
  "evidence_has_2026": false
}
```

| Cited doc | Chunk ID | Metadata | Rendered rule year |
|---|---|---|---|
| Resource Centre overview | `45f9dcbb-5044-56fd-a848-5af03872c684` | `document_year=2026`, fetched 2026-06-01 | 2026 |
| Resource Centre main content | `832135f1-6035-5fd8-8b80-c26ff40537f7` | `document_year=2026`, fetched 2026-06-01 | 2026 |
| Faculty handbook | `7522623e-2948-5027-9869-7202abcb1398` | `document_year=2026`, fetched 2026-05-31 | 2026 |

The ingestion extractor permits a fetch-year fallback in
`server/rag/pipeline/ingestion/chunking/metadata_extractors.py`. At runtime,
`ContextBuilder._rule_year_from_metadata` falls back to that bare
`document_year`. The answer prompt then says to choose the highest `rule_year`
and label the year. This explains the observed wording; it does not establish
which university capacity figure is current. No source text or metadata bundle
was changed to resolve that conflict during this run.

## Next work before live-quality sign-off

Distinguish a verified publication/effective/academic year from a fetch-time
fallback when rendering existing metadata. Undated sources must remain undated;
the fetched-as-of note can retain its separate meaning. Add offline coverage
for undated conflicting public sources and preservation of explicit academic
years. Preserve the caution, citation and no-extra-completion behavior.

Likely AI scope: `server/rag/pipeline/retrieval/context_builder.py`, the answer
prompt in `server/rag/pipeline/generation/answer_generator.py` or its Phase 5
prompt module, and related tests. Any ingestion schema/bundle update is a
separate coordinated change; no ingestion, reindex or corpus edit is approved
by this finding. A live retest would need a fresh explicit budget. The current
ledger is halted and must not be reset or reused.
