import { test } from "node:test"
import assert from "node:assert/strict"
import { execFileSync } from "node:child_process"
import { compatible, waitForApi } from "./wait_for_api.mjs"

const head = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim()
const base = "https://api.example.org"
const response = (revision, status = "ready") =>
  Response.json({ status }, { headers: { "x-aura-revision": revision } })

test("allow a frontend-only successor but reject any changed backend input", () => {
  const old = "a".repeat(40)
  const calls = []
  assert.equal(compatible(old, (...args) => { calls.push(args); return head }), true)
  assert.deepEqual(calls[1], ["merge-base", "--is-ancestor", old, "HEAD"])
  assert.deepEqual(calls[2], ["diff", "--quiet", old, "HEAD", "--", "server", "data", "render.yaml", ".dockerignore"])
  assert.equal(compatible(old, cmd => { if (cmd === "diff") throw Error(); return head }), false)
  assert.equal(compatible("--help"), false)
})

test("retry starts and missing revisions, require ready and current", async () => {
  const replies = [response(head, "starting"), response(""), response(head)]
  await waitForApi(base, async url => {
    assert.equal(url.pathname, "/health/ready")
    return replies.shift()
  }, async () => {}, 3)
  assert.equal(replies.length, 0)
  await assert.rejects(waitForApi(base, async () => response(""), async () => {}, 2), /Keeping/)
  await assert.rejects(waitForApi("http://example.org"), /HTTPS/)
})
