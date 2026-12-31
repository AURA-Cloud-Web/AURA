# RAG pipeline and prompt review — 31 December 2026

Review base: `761cae38e5272d1f6358c8bed94bf3b7d73421f9` (main after PR 302).
This is a code and fixture review, not a production accuracy measurement. No hosted
model, vector store, reranker, ingestion, database or deployment was called by the
new tests. PRs 303 (fee evidence), 304 (corpus cleanup) and merged PR 301 (account
binding) are separate; this review does not modify them or the corpus.

## Why these changes

The checked-in [27 December answer audit](../server/rag/eval/answer_audit_2026_12_27.json)
reports **84/110** passing; [held-out audit](../server/rag/eval/answer_audit_unseen_2026_12_27.json)
reports **19/20**. The 26 failures include 14 missing-fact reasons, seven unlisted-source
reasons, four unexpected not-found, three unexpected refusals, two no-citation, two
unexpected answers and one unexpected clarification (categories overlap). Hard
multi-hop was 8/15 and malformed input 1/5. All 30 no-answer/false-claim/prompt-attack
cases passed that run. The older 45/110 baseline used different conditions and the
twenty held-out cases are too small for a population accuracy estimate. The detailed
[retrieval ablation](architecture.md#how-well-it-works) indicates packing/selection
losses even when an answer passage is among candidates; the checked-in audit
does not establish whether each missing fact was absent from context or omitted
by the writer.

The following defects were reproduced with mocked providers:

- A truncated answer that cited nothing was automatically assigned the first three
  document IDs in buffered and streamed generation. A model-authored
  `[Sources: ...]` could also masquerade as internal source bookkeeping.
  Neither is evidence: the server must build its own marker solely from valid
  inline IDs, even with quality guards off. An incomplete result retains real
  citations if emitted, but never borrows uncited sources or enters a successful
  response cache. Unclosed model thinking is removed before output interpretation.
- A legacy plan returning invalid or non-finite confidence could receive confidence
  1.0, applying an unjustifiably strict metadata filter. Invalid confidence now
  stays neutral (0.5). A token-truncated planner or rewrite is not a trusted plan;
  fall back to the original question or existing bounded recovery.
- The answer-level number check used the union of cited documents. Swapped fees
  from two documents could pass. A new **optional** claim-local lexical check
  narrows the comparison to the immediate inline citation group (or exact evidence
  IDs in structured Node 17 synthesis). It explicitly does NOT prove semantic
  entailment. Derived arithmetic, formulations and metadata-only dates can create
  false warnings. Keep it disabled until measured.
- Reserved context tags are escaped in retrieved text, and an evidence note now
  distinguishes no retrieval from retrieved-but-unpacked evidence. Missing actual
  document bodies must not trigger a public-answer model call merely because
  control notes contain text.

The base generation system prefix was compacted from 4,262 to 3,986 characters
while preserving DAU scope, privacy, exact counts, bounds/units and relevant
qualifiers. The shared planner and legacy retrieval-planner prompts explicitly
retain all requested facets and don't guess a missing multi-hop entity.
The legacy rewrite now separates trusted system instructions from JSON query and
history data. These changes do not add provider calls or increase the context cap.

## Request flow and boundaries

| Stage | Runtime implementation and evidence contract |
| --- | --- |
| API / history | `server/api/routes/chat_routes.py`: identity, quotas, deadline, context selection, safe rolling history, optional context-free cache. `history_hygiene.py` now drops warned/truncated exchanges from future memory. |
| Understand, protect, route | `aura_chat_graph.py` uses preprocessing, safety/wellness, reference restoration, compound detection, typed intent/academic scope and execution-plan gates. The personal/timetable/Pulse lanes are separate from university-document answers. |
| Two planner paths | `campus_pulse.unified_planning()` selects one utility plan + validation/repair, otherwise legacy understanding, rewrite, classifier and per-question retrieval plans; Campus Pulse forces unified planning when enabled. The Render Dockerfile enables Pulse and quality guards, even though the blueprint shows unified planner=false. Node 17/18 are independently gated; don't infer deployed settings from this checkout alone. |
| Retrieve and rank | `planned_retrieval.py` and `retrieval_pipeline.py` combine authoritative direct/structured lookups, BM25, Pinecone dense search, entity matches; RRF, Lambda/Pinecone reranking and lexical/dense fallback. Role/academic authorization and explicit scope filters remain independent of LLM hints. |
| Context and sources | Per-question retrieval and rank-major merge preserve question labels; expansion is bounded, documents packed by token cap, and exact source spans plus doc-ID-to-source map transmitted. `ContextBuilder` now escapes all reserved control tags. A packed excerpt is not automatically a complete list. |
| Write and check | `AnswerGenerator.generate` uses a shared prompt for both planner paths, with scoped addenda; `InferenceRouter` provides model/time/budget fallback. Both buffered and stream paths reject model-authored source markers and bound citation IDs to actual supplied documents. Output-limit with no usable visible text becomes a soft failure. |
| Node 17 and final API | Optional `execution_routing` verifies authorization/applicability, maps claim refs and seals the result. Independent operations use structured claim lists; truncated JSON is discarded, invalid cross-requirement refs rejected. Legacy and structured outputs share the final cache veto. Streaming is not proof of semantic correctness; warn, preserve real citations and don't mark incomplete output as success. |
| Recovery and cache | Node 14–16 / `fallback/` performs bounded, authorized recovery and explicit limitations; `fallback_evidence.py` trims evidence without renumbering cited IDs. `response_cache.py` and Node 18 share versioned corpus + prompt + role/scope identities; new provenance revision and flag isolate stale answers, incomplete/cautioned entries rejected. |

## Runtime prompt inventory

This table covers model-call prompts/inline model instructions found by tracing all
non-test, non-evaluation Python completion and LangChain call sites in the current
server. It also includes the speech vocabulary prompt and model-visible tool
instructions; archived research/eval prompts are not request-time templates.

| Prompt location / symbol | Purpose and review |
| --- | --- |
| `retrieval/query_understanding.py:_SYSTEM_PROMPT`, `_build_user_prompt` | Legacy standalone/decomposition and transform detection. Existing preserves order, explicit scope and language, but history markup with embedded delimiters and clipped questions should be adversarially tested. |
| `understanding/understanding_engine.py:_SYSTEM_PROMPT` | Contextual clauses, dependencies, selected history IDs, correction precedence. Explicit no-invention/permission rules and JSON contract; unresolved references need fail-closed tests. |
| `understanding/prompts.py:SEMANTIC_UNDERSTANDING_SYSTEM_PROMPT`, `build_semantic_user_payload` | Semantic extraction of protected spans, entities, inheritance and multi-hop dependencies. Already asks not to invent intermediate IDs. Model labels are proposals; deterministic validators/authorization must stay authoritative. |
| `intent_planning/semantic.py:PROMPT` and repair payload | One intent/domain label per approved question, strict enum and IDs; keep safety and intent validation outside model. |
| `retrieval/query_rewriter.py` inline instructions | Reference resolution on the legacy path. **Changed:** static system instructions, untrusted JSON history/query, only unique resolution, preserve all constraints; truncated or overlength output uses original. |
| `retrieval/query_planner.py:SYSTEM_PROMPT`, scope hint | Legacy entity/field/section retrieval plan. **Changed:** explicit untrusted-query and unknown role/year handling; reject truncated plan and correct invalid confidence. Typed exact values in plan do not grant permissions. |
| `retrieval/folder_planner.py:PROMPT/PULSE_PROMPT`; `QueryPlanner.plan_turn/repair_plan` retry instructions | Unified routing/safety, at most three retrieval searches and Pulse lane. **Changed:** retain all parts when grouping, no invented join entity; reject truncated plans. Three-search ceiling remains a real recall/coverage risk for long compound asks. |
| `prompts/retrieval.py:MULTI_QUERY/COMPRESS` via `multi_query.py`, `langchain_retrievers.py` | Optional paraphrase and extractive compression (Render off). Original query retained, range extraction bounds verified, but human-role-only templates and lossy compression can still drop qualifiers. Keep off until separate ablation. |
| `personal_query_classifier.py:CLASSIFIER_PROMPT` | PUBLIC/PERSONAL/MIXED/AGGREGATE proposal; public directory vs private records. Fallback PUBLIC must remain constrained by explicit privacy and DLS. Classifier's generic private-record descriptions exceed available live records; avoid interpreting routing as access. |
| `guardrails/query_guardrail.py:system_prompt` | SAFE/UNSAFE/OFF_TOPIC, explicitly distinguishes official faculty details. Default SAFE on ambiguity designed for downstream hard checks; mixed legitimate/off-topic cases and data-vs-instruction wording are residual evaluation targets. |
| `guardrails/wellness_guardrail.py:_SYSTEM_PROMPT` | DISTRESS/NOT_DISTRESS, fixed vetted reply and keyword fallback. Keep this independent of RAG prompt and test with red-teamed negation/informal language rather than weaken it. |
| `generation/answer_generator.py:SYSTEM_PROMPT`, dynamic question/profile/history/tracking and course-policy/service-hour instructions, `ENTITY_SCOPE_ADDENDUM`, `GUIDANCE_ADDENDUM`, `MULTI_QUESTION_ADDENDUM`, `TRANSFORM_ADDENDUM` | Public answer with role, time, scope, evidence, procedural and comparison constraints. **Changed:** compact scope/currency, cite each link of a multi-hop chain, don't emit internal source marker, no evidence abstention, validate real inline IDs, and optional per-claim figures/dates. Transform uses prior reply only; unsafe/incomplete history is excluded but old unverified summaries and ambiguous prior-answer selection still need evaluation. |
| `prompts/answer_context.py:DATE_CONTEXT/CITATION_REMINDER` | Current IST date as interpretation, never evidence of a deadline; reminders for exact fee type and citations. Pattern checks cannot validate factual relationships. |
| `aura_chat.py:PERSONAL_DATA_SYSTEM_ADDENDUM` | Tool-grounded personal records; says ERP data is live if block exists. The live service support and block provenance must remain server-verified, not inferred from model text. Do not change personal tool capabilities here. |
| `execution_routing/graph_adapter.py:_synthesize_batch`; `response_pipeline.py:_build_grounded_prompt_payload` | Structured claim/evidence IDs per requirement, conflicts and limits. **Changed:** explicit scope/link constraints, reject output-limit JSON, optional per-claim number/date/fee check; local check failure leaves the section unanswered rather than fabricating a complete answer. |
| `memory/conversation_memory.py:SUMMARY_SYSTEM_PROMPT/SUMMARY_USER_TEMPLATE` | Rolling digest separates user facts from "Told:" claims and hedges. Future answers need fresh evidence; old warning/summary provenance cannot be treated as DAU facts. |
| `timetable/calendar_query_normalizer.py:_build_system_prompt`, intent catalog + context | Canonical date/time/operation proposals, exact intent allowlist, clarification on ambiguous writes. Long catalog is justified by typed tasks; no write authorization from history/LLM. |
| `timetable/intent_extractor.py:_SYSTEM_PROMPT` + user context | Calendar goal/schedule parameters, strict output schema and missing-field rules. Check current time, dates and confirmation in deterministic validators. |
| `timetable/agent.py:PERSONAL_SYSTEM_PROMPT/PUBLIC_TIMETABLE_SYSTEM_PROMPT`, date/relative-time hints + tool schemas; `p&q/calendar_mcp_system_prompt.md` / `prompt_loader.py` | Personal/public schedule and calendar MCP tool answers. Tool outputs are source of truth; defaults such as section A and read-only inferred times should be tested against missing cohort details. Confirmation prompts and write results are server-controlled, not model authority. |
| `campus_pulse/nodes.py:EXTRACT/TEACHING/GROUNDING` | Parse and ground anonymous feedback; separate peer claims from official facts, no identification. Inferred ratings are subjective and must stay separate from factual documents; existing moderation/confirmation remains essential. |
| `speech.py:UNIVERSITY_PROMPT` / vocabulary config | Whisper spelling hints; not an answer generator; useful for proper names but ASR may still introduce an acronym or digit. |
| `langchain_runtime.AuraChatModel`, `inference_router.py` | Transport/wire roles/model parameters, fallback only; no independent fact-authoring prompt. No new model or provider use here. |

## Rollout / validation

- Provenance, truncation and malformed-confidence fixes are deterministic correctness
  changes; the new experimental lexical claim-local check defaults **off**.
  Enable only in an isolated evaluation environment:
  `AURA_RAG_QUALITY_GUARDS=true AURA_CLAIM_LOCAL_GROUNDING=true`.
  Run the same pinned corpus, planner, provider/model and fresh holdout with
  the new switch off/on. No provider calls for unit tests. The response-cache version
  incorporates the switch, so switching modes does not reuse prior mode's answers.
- Offline malicious marker tests split output per character, verify no fabricated
  internal marker is emitted or cached, validate original inline refs, interrupted
  reasoning, no-evidence bodies, structured Node 17 and planner-mode configurations,
  in addition to normal buffered/streamed answers and abstentions. The focused expanded offline run passed 929 tests with one skip; provider clients were mocked or used dummy keys, and no full hosted answer audit was run.
- A lexical check cannot show that a cited source semantically entails a claim,
  identifies the right entity, or supports a calculated result. The optional check
  flags (or withholds structured section) when the cited body has no matching
  number/date/amount; manually review derived totals and year labels.

### Next priorities (not claimed fixed)

1. **Evidence coverage:** rerun the audit on the post-303/304 corpus and pin a new
   holdout. For each of the 26 misses, log gold passage present among candidates,
   after rerank, after packing and in final citations; distinguish source mismatch
   from missing required facts. Prioritize independent sources for hard multi-hop
   (e.g. placement role holder → correct profile). A dependency-aware second
   retrieval for a proven identity should be budget-gated and schema-validated;
   never substitute a plausible identity. Improve this only with measured coverage.
2. **Evidence not-found vs completeness:** add per-field missing-evidence metadata
   (and explicit incomplete table/list spans); do not increase top-k blindly.
   Evaluate retrieval recall by question/facet and no-answer precision via
   existing ablation. Avoid silently relying on old year, similarly named
   programme/person, or a source selected merely for keyword overlap.
3. **Grounding and stream tradeoff:** retain real evidence-to-claim links on both
   graph paths. Older callers with no citation map currently have a positional
   compatibility fallback, and disabling strict citations intentionally returns
   retrieved candidates, not verified support. Audit/replace those callers before
   removing compatibility. A separate entailment/claim verifier can improve
   semantic evidence matching but would cost time/quota; start with deterministic
   tests and measure false-warning rate before considering a paid verifier. A live
   streamed sentence cannot always be retracted; consider bounded buffering only
   for high-stakes factual categories with explicit latency tradeoff.
4. **Prompt boundaries and memory:** broaden mixed-language, compound, wrong
   source/year and adversarial document tests. Treat restored user summaries and
   previous-answer transforms as untrusted; preserve unresolved references.
   Move the generated profile-name update tag to a typed, explicit user intent
   flow rather than letting the model propose writes from general answer output.
   Keep safety, calendar and peer opinion controls separate.
5. **Regression gate:** run all 110 original + 20 held-out, then a new unseen
   30-case set (multi-hop/compound joins, conflicting/undated sources, incomplete
   lists, no evidence, adversarial markers, and transformed context). Record
   required-fact coverage, correct-source precision, unsupported-claim rate,
   abstention precision/recall, time/call/TPM and streaming completion parity.
   Do not promise perfect answers or quote a new accuracy number without a pinned run.
