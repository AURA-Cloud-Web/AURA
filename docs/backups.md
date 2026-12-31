# Database backups

Every night a GitHub Action dumps AURA's database, encrypts the dump, restores it into a throwaway
database to prove that it works, and keeps it as a release in a private repository. The newest 30
stay. A backup that does not restore is not kept, and the run fails, so GitHub mails whoever last
changed the schedule.

Nothing runs until it is set up. Someone with admin rights does this once.

## Set up

1. Make a **private** repository for the backups, with a README so that it is not empty.
2. Make a fine-grained personal access token for that repository alone, with **Contents: read and
   write**. Note its expiry date: backups fail from that day until it is renewed.
3. In AURA's **Settings → Secrets and variables → Actions**, add:

   | Kind | Name | Value |
   |---|---|---|
   | Variable | `BACKUP_REPO` | `owner/name` of the private repository |
   | Secret | `BACKUP_REPO_TOKEN` | The token |
   | Secret | `BACKUP_DB_URL` | The same address as the backend's `AUTH_DB_URL` (Supabase's session pooler) |
   | Secret | `BACKUP_PASSPHRASE` | A long random passphrase |

4. Keep the passphrase somewhere else too, such as a password manager. GitHub never shows a secret
   again, and without the passphrase no backup can be opened.
5. Run **Actions → Database backup → Run workflow** and look for the new release.

GitHub switches a schedule off after 60 days without a commit in a public repository. It mails first, and
**Enable workflow** on the same page switches it back on.

## Restore

You need Docker, gpg, the passphrase and an **empty** database, such as a new Supabase project.
The script stops if the target already has tables.

```bash
gh release download --repo owner/name --pattern 'aura.dump.gpg'      # the newest one
export BACKUP_PASSPHRASE='...'
export TARGET_URL='postgresql://...'
scripts/restore_db.sh aura.dump.gpg
```

Then point `AUTH_DB_URL` on Render at the new database.

## What is not in a backup

- The secrets on Render and Vercel. Without the key that encrypts users' own model keys, those rows
  restore but cannot be read, and people have to add their keys again.
- Redis, which holds only quotas and cached answers.
- Pinecone, which is rebuilt from the committed bundle. Create an empty `aura` index with 768 dimensions
  and the cosine metric, then run `python scripts/incremental_bundle.py --rebuild` with
  `PINECONE_API_KEY` and `PINECONE_INDEX_HOST` set. The whole bundle needs about 4 million embedding
  tokens. If the month's limit is reached, run the same command again the next month: it goes on where it stopped.
