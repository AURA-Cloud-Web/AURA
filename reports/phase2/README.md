# Phase 2 corpus evidence

These reports cover the local university-document corpus, not user chats or credentials.

- `audit-before.json`: read-only authorization/YAML/duplicate audit before cleanup.
- `removals.json`: every removed path, retained canonical path, and content-hash evidence.
- `access-policy.json`: owner-approved source classification and recognized hosts.
- `authorization-changes.json`: per-file access decisions and the 254-source review queue.
- `audit-after-authorization.json`: 1,675 documents, no YAML or authorization problems.
- `document-coverage.json`: source-only academic scope and programme coverage; chunk/token counts require the CI dry run.

Identical text alone does not justify broadening access: an explicitly restricted copy takes precedence over an unlabelled duplicate. Shared URLs are review candidates, not automatic deletions. Historical academic versions remain distinct when they apply to different admission cohorts.

The owner approved retaining existing restrictions, granting public-source documents public access, limiting intranet/ecampus sources to students and faculty, and limiting unknown-source documents to superadmin pending review. No real embedding or LLM calls are authorized by these reports.
