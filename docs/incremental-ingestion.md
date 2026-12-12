# Incremental retrieval updates

A push to `main` that changes `data/**` starts **Prepare incremental retrieval bundle**.
For changes that already landed before the workflow was installed, run that workflow manually on `main`.
It compares source hashes with the committed index, chunks only new and modified files, removes stale passages and rebuilds the entity index, manifest and Render corpus version. The preparation job uses no Pinecone credentials.

## Review and publication

- Enable **Allow GitHub Actions to create and approve pull requests** under Actions → General for automatic PR creation. The job only creates PRs. If disabled, the generated branch appears in the job summary and can be proposed manually.
- Review the generated PR against the latest data. Close superseded proposals. The default GitHub token may suppress downstream PR workflows, so preparation runs the bundle tests itself.
- Merge the current bundle PR through normal branch protection. Changes to the metadata file on main trigger **Publish merged incremental retrieval bundle**. Render tracks the server files and version in the same commit. Actual rollout depends on the Render service syncing the blueprint.
- The publisher needs repository secrets `PINECONE_API_KEY` and `PINECONE_INDEX_HOST` for the existing `aura` cosine index, default namespace, 768 dimensions, using `llama-text-embed-v2`. It never creates an index. Confirm that this is the same embedding model as the existing corpus.
- The estimated four-million-token guard applies to changed passages. Check remaining provider quota separately. The ID checks also consume reads.

## Recovery

Render and Pinecone update independently, so the two can temporarily differ. Wait for the publish run and Render rollout before merging another bundle. A failed upsert stops stale-ID deletion. Rerun a failed publish job on the same merge after correcting credentials or quota. The job reads the original pre-merge metadata, so retries can re-embed changed passages. It refuses a superseded metadata file, unknown IDs or missing unchanged IDs. If the baseline differs, reconcile it with the last successful bundle before publishing. Do not use the full upload workflow to retry against a populated index.
