# Incremental retrieval updates

A push to `main` that changes `data/**` starts **Prepare incremental retrieval bundle**.
For changes that already landed before the workflow was installed, run that workflow manually on `main`.
It compares source hashes with the committed index, chunks only new and modified files, removes stale passages and rebuilds the entity index, manifest and Render corpus version. The preparation job uses no Pinecone credentials.

## Automatic publication

- Review the source changes in the original PR. On main, preparation runs the bundle tests and commits only metadata, the entity index, the manifest and Render version if changed. Changes to the preparation workflow also trigger a catch-up run.
- A fast-forward push with the repository token does not start another push workflow. Preparation calls **Publish merged incremental retrieval bundle** directly with the new commit. Its parent supplies the previous index. Only the publisher receives Pinecone secrets.
- If main advances during generation, rerun preparation on the latest main. If branch protection blocks the push, the workflow proposes a separate branch and PR. If Actions cannot create PRs, use the branch in the job summary. Merge only the latest proposal. A normal metadata merge still triggers publication using the pre-push index.
- Render tracks the server files and version in the same commit. Actual rollout depends on the Render service syncing the blueprint.
- The publisher needs repository secrets `PINECONE_API_KEY` and `PINECONE_INDEX_HOST` for the existing `aura` cosine index, default namespace, 768 dimensions, using `llama-text-embed-v2`. It never creates an index. Confirm that this is the same embedding model as the existing corpus.
- The estimated four-million-token guard applies to changed passages. Check remaining provider quota separately. The ID checks also consume reads.

## Recovery

Render and Pinecone update independently, so the two can temporarily differ. Wait for the publish run and Render rollout before merging another bundle. A failed upsert stops stale-ID deletion. Use **Re-run failed jobs** on the original run to retry publication with the same commit after correcting credentials or quota. The job reads the original pre-merge metadata, so retries can re-embed changed passages. It refuses a superseded metadata file, unknown IDs or missing unchanged IDs. If the baseline differs, reconcile it with the last successful bundle before publishing. Do not use the full upload workflow to retry against a populated index.
