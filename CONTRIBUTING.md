# Contributing

Thanks for helping with AURA. The team is small, so the process is light: a branch, a pull
request, green checks and one review.

## Before you copy or submit work

Read [NOTICE](NOTICE) first. The permission in [DAU's license](LICENSE-DAU) section 2.2
to fork and run inherited code locally is specific to contributions back to
[Aura-DAU/aura](https://github.com/Aura-DAU/aura). For work here, verify you have
permission for every component you use before following the setup instructions.

For new work under [ACSL](LICENSE), review [CLA.md](CLA.md) and record your express
acceptance for the relevant commit or arrange separate written terms. Identify external
sources and exclusions. Check [data rights](DATA_LICENSE.md) and [branding](TRADEMARK.md)
where applicable. Report vulnerabilities privately under [SECURITY.md](SECURITY.md).

## Setup

Node.js 22, Python 3.11 and Docker. The [README's quick start](README.md#quick-start) gets the
frontend, the backend and a local PostgreSQL running. The [architecture page](docs/architecture.md)
explains how a question flows through the code.

## Workflow

1. **Open or pick an issue**, so two people don't build the same thing.
2. **Branch from `main`** as `<your-name>/<topic>`, for example `madhav/rag-typo-acronym-guards`.
   Never commit to `main` directly.
3. **Commit in [Conventional Commits](https://www.conventionalcommits.org/) form:**

   ```
   <type>(<scope>): <what changed, in the imperative>

   types:  feat, fix, perf, refactor, test, docs, chore, ci, style
   scopes: rag, ai, chat, api, db, pulse, ui, pwa, infra, deps, ...
   ```

   Keep the subject at 72 characters or fewer. A `fix` needs a body that explains the root cause.

4. **Run the checks** for the part you changed:

   ```bash
   # frontend, from aura/
   npm run lint && npm run type-check && npm test && npm run build

   # backend, from server/rag/
   PYTHONPATH=..:. pytest pipeline/tests
   ```

5. **Open a pull request against `main`.** Say what changed, why, and how you checked it, and only
   claim what you actually ran. Add screenshots for UI changes and link the issue
   (`Closes #<n>`).

## Review and merge

- Check the permissions for reused material and each contributor's acceptance for new
  covered work. Resolve any gaps before merging.

- Every change reaches `main` through a pull request. Ask a teammate to review it, and wait for
  CI to pass before merging.
- **The pull request title becomes the release note.** Releases are cut automatically from
  Conventional Commits on `main`: `feat` gives a minor version, `fix` and `perf` a patch, and a
  `BREAKING CHANGE:` footer a major one. See [RELEASES.md](RELEASES.md).
- When CI passes on `main`, the frontend is uploaded to Vercel, checked, and put live. If it does
  not work, the last version comes back by itself. The backend deploys from
  [render.yaml](render.yaml) when `server/`, `data/` or the blueprint change, also after CI, and
  the running version stays until `/health/ready` says that the new one can answer questions.

## Things that are easy to get wrong

- **Secrets.** Real keys go in `.env` and `.env.local`, which git ignores. When you add a setting,
  document it with a placeholder in `server/rag/.env.example` or `aura/.env.example`.
- **New behaviour goes behind a flag.** Retrieval and generation changes ship behind an `AURA_*`
  environment flag, off by default, and are switched on in [render.yaml](render.yaml) or
  [server/Dockerfile.render](server/Dockerfile.render) once they have been measured.
- **Memory.** Production has 512 MB and a single process. Don't add an in-process model or a
  dependency that pulls in torch; `server/requirements-lite.txt` is what Render installs.
- **Corpus changes.** Editing `data/` changes the corpus version. Rebuild the retrieval bundle,
  re-ingest the vectors so they match it, and update `AURA_CORPUS_VERSION` in `render.yaml`, so
  the response cache stops serving answers from the old corpus.
- **Access labels.** Every document needs an access label. Unknown or malformed labels fail
  closed, so a missing label hides a document rather than leaking it.
- **Migrations are append-only.** Add a new numbered file in `server/db/migrations/`; never edit
  one that has been applied.

## Using AI coding agents

Agents are welcome, but you own what you submit. Read every line an agent wrote before opening the
pull request, and make the description say what you checked, not what the agent says it did.
