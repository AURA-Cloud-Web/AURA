# AURA public retrieval benchmark

**500 distinct questions · 181 reference documents · 44 public directories · 18 domains**

BGE put the labeled passage first on 329 questions and GTE on 295. After AURA assembled the context, BGE retained it on 424 and GTE on 437.

Two private Lambda rerankers received the same authorized candidates and excerpt strings for each question. This measures whether evidence is available to the answer model. It does not score generated answers. No production traffic was used.

- [Question-level results](questions.csv) include every rank, context hit and measured latency.
- [Directory breakdown](directories.csv) covers every indexed directory with public passages.

## Results

| Path | Top 1 | Top 3 | Top 5 | Strict context | Fragment anywhere in context | Empty context |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Retrieval order | 317 (63.4%) | 405 (81.0%) | 424 (84.8%) | 429 (85.8%) | 441 (88.2%) | 0 |
| BGE | 329 (65.8%) | 414 (82.8%) | 436 (87.2%) | 424 (84.8%) | 441 (88.2%) | 9 |
| GTE | 295 (59.0%) | 419 (83.8%) | 437 (87.4%) | 437 (87.4%) | 452 (90.4%) | 0 |

Top-k measures raw ranking among the submitted passages. Retrieval order is the shortlist before model scoring. Its context column uses AURA's retrieval fallback. Strict context requires the expected source and answer fragment in the same rendered passage. The alternate column ignores source identity and can overcount common words, dates and numbers. Strict labels can undercount equivalent evidence in other sources.

| Outcome | Only BGE | Only GTE | Both succeed or both miss |
| --- | ---: | ---: | ---: |
| First | 60 | 26 | 414 |
| Top three | 11 | 16 | 473 |
| Strict context | 5 | 18 | 477 |

**Interpretation.** GTE is the stronger staging candidate under the six-second limit. It retained the labeled passage within that budget for 434 questions versus 378 for BGE. BGE wins more first positions. GTE adds eight strict context hits over the no-provider fallback, so the case for paying the reranking latency depends on downstream answer quality. The two models were tested at different concurrency levels. Rerun at matched concurrency before relying on the latency gap.

## Where evidence drops out

1. AURA put a matching passage in the initial pre-rerank pool for **457/500** questions. This pool includes AURA's source-specific lookups. A reranker cannot recover the 43 missing passages.
2. The ten-slot shortlist retained **447/500** labeled passages. It included the expected document for 482/500, so 35 cases reached the right document without the labeled section.
3. **378/500** had the fragment in the excerpt sent for scoring. The other 69 retrieved passages still had their full text available to the context builder. For research, 47 labeled passages reached the shortlist but only 15 excerpts included the fragment. Long project names frequently use up the window before skills or funding details appear.
4. AURA applies boosts, relevance thresholds, selection and context assembly after raw ranking. Gains and losses below are relative to fallback. A top-five hit can still be dropped, and a lower-ranked hit can be recovered.

| Model | Context gains | Context losses | Top five dropped | Outside top five recovered |
| --- | ---: | ---: | ---: | ---: |
| BGE | 15 | 20 | 12 | 0 |
| GTE | 16 | 8 | 1 | 1 |

### First observed loss per question

| Model | Initial miss | Shortlist miss | Empty context | Below rank five | Lost after top five | Retained |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BGE | 43 | 10 | 3 | 11 | 9 | 424 |
| GTE | 43 | 10 | 0 | 9 | 1 | 437 |

[Misses by stage](misses.csv) lists questions where at least one model's context lacked the reference. Each row is assigned to the first matching column from left to right. “Below rank five” includes only cases with nonempty context missing the target. Excerpt visibility is reported separately because the full passage can still survive. These are diagnostic labels, not causal attributions.

### Failure examples and priorities

- **Retrieve the requested field.** In row 327 a teaching question retrieved the named faculty profile in position seven but missed the teaching passage. In row 132 a research question led with publications. Test section-aware retrieval for teaching, qualifications and specialization across the entire faculty collection.
- **Preserve values in excerpts.** In row 97 both models ranked the scholarship eligibility passage first. The excerpt omitted the labeled phrase. BGE's top probability was around 0.005 and the context was empty under the 0.02 floor. GTE retained the answer. Test field-centered windows before increasing the input budget. Calibrate each model's thresholds separately on held-out questions with unanswerable controls.
- **Check alternate labels.** In row 129 a dedicated faculty profile carried the expected fact but the reference was a directory page. Inspect alternate sources before counting such misses as incorrect answers.
- **Validate in production-like staging.** Repeat with the actual planner, dense retrieval, Pinecone reranking, fallback and the answer model. Keep production routing unchanged until this comparison is available.

The empty-context column in this breakdown excludes cases already assigned to an initial or shortlist miss. BGE produced nine empty contexts overall and GTE produced none. Nonempty context can contain irrelevant material.

## Timing

| Model | Median s | p95 s | Over 6 s | Cold calls | Warm over 6 s | Strict context within 6 s | Mean billed ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BGE | 4.73 | 6.44 | 50 | 3 | 47 | 378 | 3953 |
| GTE | 2.27 | 3.32 | 3 | 3 | 0 | 434 | 1496 |

The 1,000 calls used about $0.13 of Lambda compute at the Sydney x86 list rate, before free allowances or credits, excluding storage, logging and other charges. This estimate uses billed duration from the invocation reports.

The measured round trip includes SDK and network time from the test client. Timing uses the nearest-rank p95. Calls were allowed to finish after six seconds to record model scores. The within-budget column counts successful evidence hits where the Lambda round trip took at most six seconds. It excludes the rest of chat latency. The replay does not simulate the app's cooldown, Pinecone fallback, queue saturation or live request mix. Up to five BGE and three GTE calls ran concurrently, so this is a batch benchmark. The selected Region was Sydney with x86-64, 3,008 MB per function and ONNX INT8 inference.

## Domains

| Group | Questions | Passage sent | Fallback context | BGE context | GTE context |
| --- | ---: | ---: | ---: | ---: | ---: |
| academics | 116 | 103 | 100 | 97 | 101 |
| achievements | 10 | 10 | 10 | 10 | 10 |
| administration | 6 | 6 | 6 | 6 | 6 |
| admissions | 58 | 57 | 55 | 52 | 56 |
| announcements | 9 | 9 | 9 | 9 | 9 |
| careers | 9 | 8 | 8 | 8 | 8 |
| cep | 15 | 14 | 13 | 14 | 14 |
| events | 29 | 29 | 27 | 28 | 27 |
| faculty | 64 | 48 | 41 | 47 | 48 |
| governance | 9 | 8 | 8 | 7 | 7 |
| infrastructure | 23 | 17 | 16 | 16 | 17 |
| news_articles | 6 | 6 | 6 | 6 | 6 |
| notices | 5 | 4 | 4 | 4 | 4 |
| people | 19 | 19 | 19 | 19 | 19 |
| placements | 21 | 17 | 17 | 16 | 15 |
| policies | 24 | 22 | 21 | 21 | 21 |
| research | 47 | 47 | 47 | 43 | 47 |
| student_services | 30 | 23 | 22 | 21 | 22 |

## Question sets

| Group | Questions | Passage sent | Fallback context | BGE context | GTE context |
| --- | ---: | ---: | ---: | ---: | ---: |
| FAQ | 48 | 46 | 46 | 46 | 46 |
| announcement | 24 | 24 | 24 | 24 | 24 |
| audit | 34 | 32 | 32 | 28 | 30 |
| board | 6 | 6 | 6 | 6 | 6 |
| course | 55 | 55 | 55 | 54 | 55 |
| faculty | 45 | 32 | 26 | 31 | 32 |
| fixture | 76 | 75 | 74 | 73 | 71 |
| grant | 20 | 20 | 20 | 16 | 20 |
| internship | 16 | 16 | 16 | 16 | 16 |
| mixed | 9 | 6 | 4 | 4 | 6 |
| new | 40 | 33 | 32 | 29 | 30 |
| paraphrase | 28 | 16 | 14 | 15 | 16 |
| reporting | 8 | 8 | 7 | 7 | 8 |
| scenario | 76 | 63 | 58 | 60 | 62 |
| scholar | 15 | 15 | 15 | 15 | 15 |

The first 187 rows reuse 76 folder fixtures, 34 audit items, 40 previously checked questions (set label `new`), 28 paraphrases and nine mixed-language variants. The additional 313 include 237 structured questions generated from public course records, FAQs, profiles, project descriptions, dates and governance records plus 76 manually written scenarios. The sample is stratified for coverage. Many questions share documents and syntax. It is neither an independent holdout nor an estimate of live traffic. Small categories have high uncertainty. Public scholar lookup names are withheld from the report. No candidate text, personal records, raw answers, provider keys or private URLs are included.

## Access checks

Two additional guest probes per restricted-only directory used a curated question and a source-title query. All 18 returned only public candidate and context chunks. These checks used the local retrieval route with no external calls. They do not constitute a full security audit. The restricted-only directories were `academics/academic_calendar`, `academics/course policies/autumn`, `academics/course policies/winter`, `academics/lab`, `academics/timetable`, `alumni`, `internal_policies`, `student_faculty`, `student_services/social_media`.

## Method and data dictionary

- Snapshot `f544c66` including #87, with only the retrieval module changes from #86 at `537b5e9` applied in an isolated test checkout. AURA ran the legacy standalone guest retrieval path with a fixed general plan, local BM25, entity lookup, no dense index, no query variants, MMR, compression or graph expansion. No expected folder or fact was supplied to search.
- Each source path and reference fragment was checked against the public index before evaluation. Match by case-folded word sequence after punctuation and whitespace normalization. Ranks start at one. Zero means absent. `initial_rank` is before Lambda shortlisting, `sent_rank` after shortlisting and `source_rank` ignores the fragment. `fragment_visible` checks the excerpt. The inference limit was ten passages of 255 characters each.
- Replay used the same cached candidates, checked submitted IDs and query equality, then passed the recorded model probabilities through AURA's logit conversion, legacy scoring and context builder. The fallback column uses the no-provider scoring path. Context flags are binary. `roundtrip_ms` measures the request and `billed_ms` comes from Lambda's execution report. No generation or hosted Pinecone keys were available in the test environment.
