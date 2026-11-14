# Approved focused live budget — 2026-11-14

The owner approved the immediately preceding, explicit proposal with “ok do that”:

- Three public chats, normally six completion calls total.
- Hard maximum nine completion attempts, including retries: six Groq and three Gemini.
- At most one hosted embedding request and one hosted rerank request.
- Stop on a failed check or rate limit; no automatic new run or reused approval.
- Full 180-turn evaluation remains at P7-8.

Application candidate: `f9097bd8d2e08363ba04f19cd1f9a06c2ad1c483`.
The public question and fixed-excerpt/hosted split are specified in
`../LIVE_TEST_BUDGET.md`. A persistent ledger reserves attempts before dispatch
and refuses to restart a previously started check. Provider secrets are read
only inside the approved runner; no secret values are recorded.

Execution order: Groq fixed excerpt, Gemini fixed excerpt, then the single
hosted Groq check. Fresh Pinecone credentials are available only in Actions.
The owner separately answered **"Approve CI addition and hosted check"** on
2026-11-14, approving the scoped addition to the existing `ci.yml`, committing
and pushing the runner/sanitized results to draft PR #9, and executing only the
remaining hosted check. See `HOSTED_ACTIONS_SCOPE.md` for the exact scope.

Execution finished with six completion attempts: two per check. Both fixed
checks passed. The hosted services each succeeded once, but unsupported
source-year wording failed the answer-quality check. The ledger is halted;
this approval does not permit another chat or rerunning the failed check.
See `RESULTS.md` and `OFFLINE_FINDINGS.md`.
