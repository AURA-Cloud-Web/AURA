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

Render and Pinecone update independently, so the two can temporarily differ. Wait for the publish run and Render rollout before merging another bundle. A failed upsert stops stale-ID deletion.

After a failed upload, correct the credentials or wait for the quota, then do one of these:

- Use **Re-run failed jobs** on the original run. It sends only the passages that are missing or changed. It refuses a superseded metadata file.
- Merge the next bundle. `scripts/published_versions.py` asks GitHub which upload succeeded last, and the publisher compares Pinecone with every version since then. It sends what is missing or changed and removes what is stale, so nothing from the failed upload is lost.

The publisher still stops when Pinecone holds IDs that none of these versions knows, or fewer than half of the expected ones, because that is another index. It looks back ten versions at most. Without a successful upload among them, it compares only with the version before the push. If it stops, reconcile the index with the last successful bundle before publishing. Do not use the full upload workflow to retry against a populated index.

## Finding and maintaining sources

Run the following from the repository root. The catalogue checks the staged bundle against the current tree, so a source edit will show as stale until the incremental preparation step runs.

```sh
python scripts/source_catalog.py --output /tmp/aura-internal-catalog.json
python scripts/audit_corpus.py --near-duplicates --strict --output /tmp/aura-internal-audit.json
python scripts/check_folder_retrieval.py --route planned --subfolders --directory-hints --output /tmp/aura-directories.json
```

Keep these reports internal. They can include restricted paths and questions. The catalogue prints only aggregate counts to CI. It groups files by their full relative directory and distinguishes indexed sources, aliases and supporting files. It checks source hashes, titles, permissions, folder labels, alias targets and passage counts. An alias has no independent passages. Follow its target when updating a shared source. Review similar documents with different dates or audiences separately.

| Material | Primary folders |
| --- | --- |
| Degree rules, programme structures, course offerings and teaching schedules | `academics` with the relevant subdirectory, term and year |
| Entry requirements, aid and continuing education | `admissions`, `cep` |
| Staff and scholar profiles, alumni, jobs and placements | `faculty`, `people`, `alumni`, `careers`, `placements` |
| University operations, committees and regulations | `administration`, `governance`, `policies`, `internal_policies` |
| Campus facilities, services and student activities | `infrastructure`, `student_services`, `student_faculty` |
| Research, awards and dated communications | `research`, `achievements`, `events`, `announcements`, `news_articles`, `notices` |
| Timetable input workbook | `time_table` (supporting input) |

Put title, source URL when known, dates and authorization inside the initial YAML block. Keep the source path stable for citations. Folder names never grant access. Recheck access and update aliases, references and evaluation fixtures when moving a document.

The directory replay supplies the expected folder, never a filename or an answer. Run again without `--directory-hints` to compare top-level routing. Neither replay measures the planner's ability to infer a folder or the generated answer.
