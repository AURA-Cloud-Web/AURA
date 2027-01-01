// Node 22. Verify Render is serving the backend this frontend was built with.
import { execFileSync } from "node:child_process"
import { readFileSync } from "node:fs"
import { setTimeout as sleep } from "node:timers/promises"
import { parseEnv } from "node:util"
import { pathToFileURL } from "node:url"

const git = (...args) => execFileSync("git", args, { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim()

export function compatible(revision, run = git) {
  if (!/^[a-f0-9]{40}$/.test(revision ?? "")) return false
  if (revision === run("rev-parse", "HEAD")) return true
  try {
    // Frontend-only commits do not trigger Render. Match render.yaml buildFilter.
    run("merge-base", "--is-ancestor", revision, "HEAD")
    run("diff", "--quiet", revision, "HEAD", "--", "server", "data", "render.yaml", ".dockerignore")
    return true
  } catch {
    return false
  }
}

export async function waitForApi(base, probe = fetch, pause = sleep, attempts = 40) {
  const url = new URL(base)
  if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash)
    throw new Error("Expected an HTTPS backend URL")
  url.pathname = url.pathname.replace(/\/$/, "") + "/health/ready"
  for (let i = 0; i < attempts; i++) {
    try {
      const response = await probe(url, { redirect: "error", signal: AbortSignal.timeout(5000) })
      if (response.status === 200 && (await response.json()).status === "ready" &&
          compatible(response.headers.get("x-aura-revision"))) return
    } catch {
      // Cold starts and brief network failures can recover.
    }
    if (i + 1 < attempts) await pause(10000)
  }
  throw new Error("Render did not confirm the required API revision. Keeping the current site live.")
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const base = process.env.AURA_READY_ORIGIN || parseEnv(readFileSync(".vercel/.env.production.local", "utf8")).BACKEND_URL
  if (!base || !URL.canParse(base)) throw new Error("Set the AURA_READY_ORIGIN repository variable to the Render origin")
  await waitForApi(base, fetch, sleep, process.argv.includes("--once") ? 1 : 40)
  if (git("ls-remote", "origin", "refs/heads/main").split(/\s/)[0] !== git("rev-parse", "HEAD"))
    throw new Error("A newer main revision superseded this build")
}
