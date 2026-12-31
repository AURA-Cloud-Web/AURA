# Public programme retrieval pilot · 1 December 2026

The candidate at `6656cbd` widens the existing full-question vector search only for eligible public, single-question legacy requests whose entity filter consists solely of a programme name. The entity search still targets the programme. The comparison uses the same corpus-v1 bundle, populated hosted index, legacy route and model configuration as the `aba9c78` release baseline. [Candidate](https://github.com/ParthAgrawal-07/AURA/commit/6656cbdd5157d2a1dd4398e8d7a59f0eae181d2c) · [Frozen fixture and decision rules](https://github.com/ParthAgrawal-07/AURA/blob/d258afc/.github/scripts/phase5_programme_cases.json)

## Known cases

The stage replay matched the expected contexts for all seven diagnostic cases. Both RAS passages moved into the final context at ranks 2 and 4. The ICT backlog rule moved into the final context at rank 2. The hostel-key passage still dropped after ranking. [Hosted retrieval trace](https://github.com/ParthAgrawal-07/AURA/actions/runs/46471600864/artifacts/15403521889)

The candidate answered the RAS follow-up with **6.5** in all three repeats. The public citation opened the B.Tech ICT programme page and its range contained the graduation rule on line 522. The ICT backlog answer gave **one course per regular semester** in all three repeats, with the supporting 2021–22 policy line inside the returned range. A direct check of the candidate's guest document endpoint opened both sources and verified the corresponding lines. [Six-answer replay](https://github.com/ParthAgrawal-07/AURA/actions/runs/46584396941)

The local candidate suite passed 174 focused tests. The synthetic regression reproduced both failing guest variants against the reference and recovered both on the candidate. Scoped student, cache isolation and citation coverage passed in the focused suite. Frontend type-check passed and lint reported five existing warnings and zero errors.

## Held-out comparison

**The focused pilot passed.** The two versions completed the 17-case comparison. A reviewer assessed answer text and relevant source ranges in shuffled pairs before attributing scores to the two versions.

| Measure | Baseline | Candidate |
| --- | ---: | ---: |
| Fully correct with supporting citation, answerable cases | 7/14 | 11/14 |
| Correct abstentions | 3/3 | 3/3 |
| Paired changes | | 4 wins, 0 losses, 13 ties |

The four gains came from two policy documents. The ICT Science Electives answer recovered the minimum of two courses and six credits. The ICT Rural Internship answer cited the ICT rule for three credits between semesters 3 and 4, where the baseline cited MnC. The M.Sc Data Science answer correctly said that the PGC **will** prescribe a specific probation course load. Its follow-up recovered the summer term after semester 2 and the minimum 60 hours of training. The guest document endpoint successfully opened all 11 supporting candidate ranges. [ICT policy](../../data/academics/academic_requirements/academic_requirements_for_btech_ict_program_2021_22.md#L200) · [M.Sc Data Science policy](../../data/academics/academic_requirements/academic_requirements_for_msc_ds_program_2024_25.md#L82)

Three answerable cases failed in both versions. The M.Tech EC core question was answered and cited as M.Tech ICT. The sponsored research answer gave the correct substance, but its source card omitted the governing section. The calendar question produced a generic application error in both versions. The planner supplied `rule_year` as a list and retrieval attempted to concatenate it as a string before search. These are shared failures on the frozen sample. Campus-wide accuracy remains to be measured.

Both first runs recorded three scored answers and paused when evaluator quota waits consumed the fourth turn's chat deadline. The revised evaluator accounted for those waits separately, preserving a 45-second budget for application work and the same model-call cap. Both resumed from the fourth question with saved conversation history. The calendar error was counted as a failure and both runs then completed the remaining four questions. [First baseline batch](https://github.com/ParthAgrawal-07/AURA/actions/runs/46585367671) · [First candidate batch](https://github.com/ParthAgrawal-07/AURA/actions/runs/46585372288) · [Baseline restart](https://github.com/ParthAgrawal-07/AURA/actions/runs/46586293301) · [Candidate restart](https://github.com/ParthAgrawal-07/AURA/actions/runs/46586830958) · [Baseline final batch](https://github.com/ParthAgrawal-07/AURA/actions/runs/46588667443) · [Candidate final batch](https://github.com/ParthAgrawal-07/AURA/actions/runs/46597228913)

Across the 13 comparable non-error turns measured with the revised timer, each version made 71 model calls. Reported token usage was 112,384 baseline and 112,283 candidate. Median application time, excluding evaluator pacing, was 7.95 seconds baseline and 6.82 seconds candidate. These are focused sample measurements.

The candidate advances to draft review. The tested branch carries the citation parser commit from draft PR #25. The calendar crash and the remaining source errors are recorded for release review. Launch remains subject to the independent 180-turn gate on the final candidate. [Programme retrieval draft PR #26](https://github.com/ParthAgrawal-07/AURA/pull/26)

## Calendar follow-up

Revision `dc495f1` normalizes the planner's year field before query augmentation. It keeps distinct academic year labels available to both search and section ranking. The original Silver Jubilee question returned **5 August 2026** on the hosted legacy guest route. Its source opened through the guest document endpoint and the cited range contained line 28. The focused suite passed 188 tests, including seven input-shape regressions. [Hosted replay](https://github.com/ParthAgrawal-07/AURA/actions/runs/46600445592) · [Calendar draft PR #27](https://github.com/ParthAgrawal-07/AURA/pull/27)

The saved M.Tech EC turns show two distinct failures. The first-semester course answer received only ICT and another programme's passages in its final model context. The EC policy containing both correct course names ranks third in a direct public BM25 search of the literal question. The sponsored research answer received the correct EC passage, but its indexed chunk already had the line span `41–41` while the governing rule is on line 35. These checks locate each remaining issue for review. [EC academic requirements](../../data/academics/academic_requirements/academic_requirements_for_mtech_ec_program_2022_23.md#L35)

## M.Tech EC follow-up and combined candidate

The hosted trace showed a one-item planner decomposition using the shortlist for multi-question retrieval. Its initial programme-catalogue filter excluded the curriculum source. The fallback recovered the correct passage, but it ranked tenth and missed the three selected slots. The combined candidate routes one public restatement through full hybrid retrieval and keeps the general catalogue filter for broad programme lists. [Baseline trace](https://github.com/ParthAgrawal-07/AURA/actions/runs/46601094543)

The citation repair reuses Markdown table conversion to map an exact rendered row back to the public source. The rendering comparison matched all 1,675 corpus files. On combined candidate `ce5d92a`, the public replays cited the EC programme for the two common core courses and included the sponsored research rule on line 35. Both ranges opened through the guest document endpoint. The focused backend suite passed 190 tests. [Candidate replay](https://github.com/ParthAgrawal-07/AURA/actions/runs/46602379508)

PR #28 consolidates the verified changes and is ready for review. GitHub's backend, frontend, security and four database jobs passed. Vercel reports that the commit author needs project access to create a preview. The independent 180-turn evaluation began from a fresh checkpoint on the combined revision and resumed after the first two turns. Merge is pending the evaluation and maintainer review. [Combined PR](https://github.com/ParthAgrawal-07/AURA/pull/28) · [First release batch](https://github.com/ParthAgrawal-07/AURA/actions/runs/46602916007)

### Release checkpoint

The completed 119-turn checkpoint makes the **90% repeat-agreement gate unreachable** on this run. The evaluator averages token Jaccard similarity across the three answer pairs for each fixture turn. If the first two saved answers have similarity `s`, the two similarities involving the third answer can sum to at most `1 + s` by the triangle inequality for Jaccard distance. Even granting perfect agreement to turns with fewer than two saved answers, the maximum final score is **88.25%**. The measured final score remains pending, and the continuation is finishing the remaining turns for the release review.

Across the same 119 turns, the lexical scorer passed 67 candidate answers and 64 reference answers. Expected-source hits were 81/109 and 80/109 respectively. Both answered all ten no-answer controls with an abstention. The wording of some correct responses varied. The more consequential discrepancies included the ICT foundation credits question returning 90 credits once and abstaining once, and the airport question alternately leading with 20 and 30 minutes from different documents. [Combined candidate](https://github.com/ParthAgrawal-07/AURA/pull/28)

### Final release result · 2 December 2026

**Hold PR #28.** Candidate `ce5d92a` completed **180/180** scored turns using the same fixture as `aba9c78`. Its final repeat agreement was **83.86%**, below the agreed 90% release gate. The final workflow completed successfully and saved the full evaluation artifact. [Final candidate run](https://github.com/ParthAgrawal-07/AURA/actions/runs/46706823994) · [Prior release baseline](https://github.com/ParthAgrawal-07/AURA/actions/runs/46398091545)

| Measure | Reference | Candidate |
| --- | ---: | ---: |
| Automated lexical answer passes | 97/180 | 102/180 |
| Expected-source hits | 122/165 | 122/165 |
| Abstentions on answerable turns | 10/165 | 6/165 |
| Correct abstentions on no-answer controls | 15/15 | 15/15 |
| Repeat agreement | 84.79% | 83.86% |

The RAS minimum-CPI follow-up returned **6.5** in all three candidate repeats. The foundation-credit question returned **90** twice and abstained once. The airport response led with **20 minutes** twice and **30 minutes** once, citing different university sources. These differences remain relevant alongside wording variation in the automated repeat metric. The automated answer pass count uses lexical overlap, number checks and abstention detection. A manual factual accuracy percentage was outside this checkpoint comparison.

### Frozen generation comparison · 2 December 2026

All three standalone foundation-credit requests received identical generation contexts and had successful provider responses. The context gives the requested 90-credit allocation in the ICT policy alongside 99 and 111 in documents about other programmes. The policy chunk's programme metadata is broad and its academic year is older than some unrelated results. The saved run therefore demonstrates one false abstention with relevant evidence already present. The relative effect of the competing passages and the prompt requires a controlled comparison.

The candidate prompt applies entity and programme matching before year preference, uses explicitly stated totals directly, requires citations on concise factual replies, and gives a stable fallback for unsupported questions. It keeps both applicable claims when the sources disagree and neither establishes precedence. The comparison uses the same saved public contexts on both prompt arms and repeats the foundation-credit case with only its supporting passage. The five question positions cover the observed failures and two checks for factual grounding. The release evaluation and its 90% gate remain independent. [Candidate comparison](https://github.com/ParthAgrawal-07/AURA/actions/runs/46846272385)

The expected-URL metric also misses valid alternative sources on this fixture. The policy citing 90 has a public document path and no confirmed external URL. The source of the 2023 accreditation can be its certificate while the fixture expects the About Us page. The campus contact page supports Gandhinagar while the fixture likewise expects About Us. These examples explain some URL mismatches without assigning a corpus-wide accuracy estimate or changing the automated scores.

The revised prompt passed 197 focused backend tests, including grounding, citation, privacy and release-fixture checks. The same revision passed the Render free-tier container probe under 512 MiB of memory and 0.1 CPU. It loaded 27,638 chunks, peaked at 415.48 MiB, initialized the graph in 46.497 seconds and served the document request with HTTP 200. The probe used mock chat calls. The live deployment smoke remains pending. [Render memory check](https://github.com/ParthAgrawal-07/AURA/actions/runs/46846859615)

The old cluster deployment workflow is manual. The Render and Vercel dashboards prompted for sign-in, and PR #28's Vercel check rejected the Git author's project access. Keep the private repository and use the owner deployment route in the launch plan. The final code still needs independent PR approval and the live checks on the chosen Render and Vercel services. [Vercel check](https://github.com/ParthAgrawal-07/AURA/pull/28/checks) · [Deployment and launch phases](../../docs/notes/AURA_LAUNCH_PLAN.md#phase-7-deployment)

The frontend files match the checkout used for local checks. Type-check and the production build passed. Lint reported zero errors and five existing warnings. All 199 tests passed with two workers after a concurrent build and test attempt hit one timeout. The local build warned that its linked dependency folder was outside the standalone tracing root, so the Vercel build is still needed to verify hosted packaging.

The candidate also passed the broader local backend suite with the CI module exclusions and dummy auth settings. Pytest reported 1,305 passes and 72 skips.

#### Comparison result

All 25 calls completed. The visible airport answers retained both estimates and both supporting citations in each arm. Repeat agreement rose from 67.84% to 97.28% for that question, and from 63.44% to 100% for the unsupported MBBS fee question. The two control questions retained their requested facts. For ICT foundation credits, however, the original prompt answered and cited the 90-credit policy in two of three calls, and the revised prompt did so in one of three. The revised prompt does not advance to the release PR.

With only the supporting passage, the original prompt answered and cited the 90-credit policy in all three calls and produced identical visible text. The three other passages in the saved context are tagged for M.Tech ICT, B.Tech EVD and B.Tech MnC. This makes programme applicability in final context selection the next focused test. It does not establish an accuracy gain outside this question. [Completed comparison](https://github.com/ParthAgrawal-07/AURA/actions/runs/46846272385)

#### Programme context candidate

Revision `3912c22` uses the existing verified curriculum-policy match to exclude candidates explicitly scoped to other programmes on the single-question public route. It keeps global, same-programme and unclassified passages and skips comparative or multi-entity requests. The saved candidate replay narrowed both ICT foundation-credit contexts from four passages to one and retained their supporting line range. It kept the selected evidence for the RAS graduation CPI, Semester II social-science course and Embedded Hardware Design controls. The rebuilt input is not byte-identical to the isolated model experiment because context assembly runs on the retained chunks. [Scoped candidate](https://github.com/ParthAgrawal-07/AURA/commit/3912c2283116dd54600aebe55f20a92959ea22d0)

The focused local suite passed 220 tests, and the seven document-access tests passed. The broader local backend suite reported 1,308 passes and 72 skips with the CI exclusions. GitHub integration passed the backend, frontend, four database checks and Render memory probe at the exact candidate SHA. The capped container loaded 27,638 chunks, initialized the graph in 44.898 seconds and peaked at 415.35 MiB. The document request returned HTTP 200. [Integration checks](https://github.com/ParthAgrawal-07/AURA/actions/runs/46851640763)

A separate workflow is ready for seven public pilot turns after quota approval, including three repeats, a paraphrase and three controls. Its acceptance conditions are four correct, cited foundation-credit answers, correct control behavior and no wrong-programme citation. A passing pilot permits the independent 180-turn release check on the frozen candidate, subject to fresh quota approval. PR #28 remains open on the earlier revision pending those checks. [Pilot workflow](https://github.com/ParthAgrawal-07/AURA/tree/codex/programme-context-scope-eval) · [Release PR](https://github.com/ParthAgrawal-07/AURA/pull/28)

#### Approved live checks

The seven-turn pilot passed on `3912c22`. The three original questions and their paraphrase all returned 90 credits, with citation ranges containing policy line 91. The three original responses were identical. Their final contexts retained ICT and shared institutional passages. The RAS graduation question gave 6.5 CPI, EVD exploration gave 8–10 students, and the unsupported practicum question abstained. All 35 provider calls returned HTTP 200. [Pilot result](https://github.com/ParthAgrawal-07/AURA/actions/runs/46852972546)

The newly approved release evaluation started from zero on the same pinned candidate and fixed 180-turn fixture. The evaluator uses two-turn checkpointed batches with the existing provider pacing. The 90% repeat-agreement requirement and manual correctness and citation review still apply. [First release batch](https://github.com/ParthAgrawal-07/AURA/actions/runs/46854579687)

At the 155-turn checkpoint, 35 positions had three answers and 25 had two. The measured agreement on finished positions and the Jaccard-distance upper bound on unfinished positions cap the final score at 89.89%. The release gate is unreachable on this run. The evaluator is finishing the approved fixture for the final correctness and citation comparison. [155-turn checkpoint](https://github.com/ParthAgrawal-07/AURA/actions/runs/47017759240)

#### Final release result · 3 December 2026

Hold the release. Candidate `3912c22` finished all 180 scored turns on the same fixture as `ce5d92a`. The final artifact and its local checkpoint have identical SHA-256 hashes. Two unscored quota interruptions were retried from the last saved checkpoint. [Final release run](https://github.com/ParthAgrawal-07/AURA/actions/runs/47024961260)

| Measure | Previous candidate | Scoped candidate |
| --- | ---: | ---: |
| Automated lexical answer passes | 102/180 | 102/180 |
| Expected-source hits | 122/165 | 123/165 |
| Abstentions on answerable turns | 6/165 | 3/165 |
| Correct abstentions on no-answer controls | 15/15 | 15/15 |
| Repeat agreement | 83.86% | 88.26% |

All six ICT foundation-credit answers gave 90 and cited the policy range containing line 91. The RAS graduation follow-up gave 6.5 with supporting citations on all three repeats. The 90% repeat-agreement gate failed. The automated lexical pass count does not establish factual accuracy across student questions. [ICT policy](../../data/academics/academic_requirements/academic_requirements_for_btech_ict_program_2021_22.md#L91)

The fifteen correct no-answer replies still differed enough in wording to account for 2.61 percentage points of the repeat-agreement shortfall. In addition, one standalone accreditation answer and one conversation answer described the A+ announcement as being from 2026. The saved context labeled an undated achievement page with a 2026 rule year matching its fetch year. The certificate puts the award in 2023. Test date provenance and abstention wording separately on these saved cases before considering another full evaluation. [Accreditation certificate](../../data/achievements/institutional/naac_accreditation_certificate_2023.md#L21)

PR #28 remains open on `ce5d92a`. The scoped patch and its evaluation runs are available for the next review. [Release PR](https://github.com/ParthAgrawal-07/AURA/pull/28) · [Scoped candidate](https://github.com/ParthAgrawal-07/AURA/commit/3912c2283116dd54600aebe55f20a92959ea22d0)

#### Consolidated date-grounding candidate

PR #28 now includes the verified ICT retrieval change and source-date fix at `2e05bb2`. Drafts #25, #26 and #27 were closed after their tip commits were confirmed in the PR's history. The date fix reuses the existing source-label check when a stored year matches the fetch year. Fetch timestamps stay out of the model request and remain in the citation note. The frozen NAAC replays lost the unsupported 2026 rule-year label, and the ICT control kept its 2021–22 academic label. These were offline request replays with mock provider responses. [Release PR](https://github.com/ParthAgrawal-07/AURA/pull/28)

Local checks passed 1,315 backend pipeline tests with the CI exclusions, 68 evaluation and API regression tests, and 199 frontend tests. The seven-turn hosted date pilot is prepared for separate quota approval. The pilot includes both the accreditation cases and a real 2026 calendar event. [Pilot workflow](https://github.com/ParthAgrawal-07/AURA/tree/codex/programme-context-scope-eval)

The approved hosted date pilot passed all seven cases on `2e05bb2`. All four NAAC answers gave A+ and 2023 with supporting citations. The 2026 fetch date appeared only in the citation note. The real 5 August 2026 calendar event and ICT's 90-credit requirement retained their correct citations. The unsupported practicum question abstained. All 35 provider calls returned HTTP 200. This pilot provides focused grounding evidence. A full release evaluation on the new revision remains pending. [Hosted date pilot](https://github.com/ParthAgrawal-07/AURA/actions/runs/47085589179)

#### Approved merge · 3 December 2026

The release owner approved an 85% repeat-agreement cutoff for this release and accepted the 88.26% full result on `3912c22` together with the seven focused hosted checks on `2e05bb2`. PR #28 was squash-merged as `61b8568`. The `main` tree matched the tested candidate. The Vercel preview was blocked before merge, and the live deployment smoke remains pending. [Merged PR](https://github.com/ParthAgrawal-07/AURA/pull/28) · [Main commit](https://github.com/ParthAgrawal-07/AURA/commit/61b8568e273779cb8e637365c0d688d51ba7eb99)
