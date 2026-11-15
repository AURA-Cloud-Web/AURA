# Remaining hosted check: concrete workflow scope

Execution status: [run 43617994279](https://github.com/ParthAgrawal-07/AURA/actions/runs/43617994279)
completed. Services succeeded once each, but the hosted answer-quality assertion
failed on unsupported source-year wording. Live calls are stopped; the final
ledger and diagnosis are in this folder. The scope below records the approval.

Groq and Gemini fixed-excerpt checks passed using four completion attempts
combined. Each returned 450 users and the correct Resource Centre citation.
The remaining approved check allows at most three further Groq attempts, one
Pinecone query embedding, one public-filtered index query and one hosted rerank.
Unused capacity is not permission for additional chats or reruns.

The private provider keys are local. Fresh Pinecone credentials are stored only
in GitHub Actions secrets. They will stay there; the old local environment will
not be used and no key will be copied out of Actions.

## Approved active-file change

Target: `.github/workflows/ci.yml`.

The complete proposed file is `phase5-focused-live.yml.proposed` in this folder.
It records the reviewed addition, now applied to the shared workflow after the
owner answered **"Approve CI addition and hosted check"** on 2026-11-14.
Final preflight adds read-only Actions permission for the one-dispatch check
and full Git history so the runner can verify the pinned application tree.

- Add the `phase5-focused` manual check option and one matching job to the
  existing registered CI workflow. Retain its current checks/defaults.
- Reuse the existing approval input field with the new Phase 5 token, keeping
  the workflow's input count within ten. No baseline approval token is reused.
- Refuse job reruns and any second manual dispatch at the same commit. Add a
  fixed job concurrency group for this approved budget.
- Run lightweight offline wire/scope tests before injecting provider secrets.
- Inject the existing fresh Groq/Pinecone secrets only into the hosted step.
  No Gemini key goes to GitHub.
- Run only `groq_hosted`; the committed ledger contains both completed local
  checks, so they cannot be repeated by the job.
- Reserve every live request before dispatch. Disable SDK retries and block
  additional embeddings, reranks, index queries, model discovery, other
  endpoints and any authorization filter wider than public.
- Upload sanitized JSON results even if the check fails.

The tested application remains Phase 5 commit
`f9097bd8d2e08363ba04f19cd1f9a06c2ad1c483`; the harness verifies the application
tree and corpus/configuration fingerprint. Only evaluation runner/tests,
reports and the approved CI addition will be committed/pushed on the existing
Phase 5 branch and draft PR #9. The native stack #7 bases stay unchanged.

This received shared-workflow confirmation under `AGENTS.md`: agents must not
"Change shared configuration files (... CI workflows)" without explicit
confirmation. The model-call budget itself is already approved and is not
being requested again. There is no merge, deployment, ingestion or rollout
activation in this scope.
