# A0 hosted diagnostic

Four public policy questions reached hosted retrieval and answer generation. Three answers included all requested facts with support in the cited model context. The fifth question, a no-answer control, triggered the unexpected-route stop. The sample was selected from the 22-question diagnostic and covers one policy family. It cannot estimate general accuracy or isolate the effect of reranking.

| Case | Observation |
| --- | --- |
| ict-01, registration | The answer correctly gave the first two days, Deputy Registrar, late fee and Academic Calendar deadline. Its citation points to the supporting rule on line 27. |
| ict-15, degree and distinction | Both thresholds were correct. Model citations 3 and 2 contain the degree minimum of 5.0 and distinction minimum of 9.0. The returned distinction source range ends at line 103, one line before the rule. |
| ict-18, semester credits | The cited table fragment supports four Calculus credits. The model context omits the semester-one total of 18 despite a returned source span covering line 143. The answer gave the course value and declined to give the total. |
| ict-08, incomplete grade | Model citation 1 contains both the next-semester make-up deadline and conversion to F. Its returned source range ends at line 60, one line before the rule. |
| single-29, unsupported practice time | The planner selected timetable. The guard returned a clarification without inventing a time. The run stopped before retrieval or answer generation for this case, leaving the intended no-evidence path untested. |

## Decision

Keep A1 conditional. Only the credits question showed the requested pattern of a correct child reaching the answer with necessary nearby evidence missing. The two source-line discrepancies are citation-location issues. Neither establishes another retrieval miss. The 180-turn release evaluation remains independent and pending.

## Execution record

[Hosted run](https://github.com/ParthAgrawal-07/AURA/actions/runs/45529941249) at commit 31564159 used the guest route and settings in the [smoke specification](a0_hosted_smoke.json). It ended with a failed CI status at the control, as required by the stop rule. Five planner calls, four answer calls, four embeddings, four index queries and four reranks returned HTTP 200. There were zero retries. The [first dispatch](https://github.com/ParthAgrawal-07/AURA/actions/runs/45529832022) stopped in workflow preflight before any provider call.

The [public traces](a0_hosted_results.json) preserve the returned answers, source spans, rendered context, candidate ranks and provider outcomes. Factual checks use the [ICT policy](../../data/academics/academic_requirements/academic_requirements_for_btech_ict_program_2021_22.md). These measurements apply to the diagnostic configuration only.
