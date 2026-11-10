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

## CI dry run and real-ingestion gate

Use **Aura CI workflow** > Run workflow > the Phase 2 feature branch > `check=corpus`, keeping `corpus_dry_run=true`. This registered entry calls the new reusable `ingest-corpus.yml` without requiring a merge first. Preparation receives no service secrets. It runs the production chunker without the memory fixture's fallback and rejects dropped sources, duplicate IDs, access changes, programme gaps, missing required years, or an estimate of 4M tokens or more. Download `corpus-dry-run` for `dry-run.json` and the corresponding chunk snapshot. The token estimate is a character-based heuristic, not a provider billing guarantee.

Real ingestion remains unauthorized until the owner reviews that report and approves monthly embedding usage. It additionally requires confirmation that the Actions secrets refer to the newly created account, `corpus_dry_run=false`, and `corpus_approval=INGEST_CORPUS_ONCE`. The executor checks the report hash and requires an empty `aura` index with matching host, 768 dimensions, cosine, AWS us-east-1. It neither creates nor clears an index. A partially completed run must be reviewed before any retry; the nonempty-index gate intentionally stops automatic re-ingestion.

Only a successful count match produces `metadata.json`, `entity_index.json` and `ingestion-result.json` in the `ingested-corpus` artifact. The workflow never pushes commits and never uploads `embeddings.npy`. P2-6 must still commit the two metadata files and set `AURA_CORPUS_VERSION=1` after the authorized real run. P2-7 needs a separate live evaluation and quota approval; no baseline score is claimed by these offline checks.

The launch ingestion enables `AURA_HIERARCHICAL_CHUNK_IDS=true`: chunk IDs include the full heading hierarchy, preserving identical text that appears under different subsections. Keep this flag enabled for any subsequent ingestion of this index, including incremental sync. Other ingestion environments keep their previous IDs by default. Identical same-document repeats with identical metadata are consolidated and reported; conflicting content/access/scope remains a hard failure.
