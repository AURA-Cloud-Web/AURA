import { readdirSync, readFileSync } from "node:fs"
import { join } from "node:path"
import { describe, expect, it } from "vitest"

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    return entry.isDirectory() ? sources(path) : path.endsWith(".ts") ? [path] : []
  })
}

/** Every `fetch(...)` call in a file, as text. */
function fetchCalls(code: string): string[] {
  return [...code.matchAll(/\bfetch\(/g)].map((match) => {
    let depth = 1
    let end = match.index + match[0].length
    while (depth > 0 && end < code.length) {
      if (code[end] === "(") depth += 1
      if (code[end] === ")") depth -= 1
      end += 1
    }
    return code.slice(match.index, end)
  })
}

describe("calls from the site to the backend", () => {
  // A silent backend would otherwise hold a route open until Vercel kills it.
  it("all carry an abort signal", () => {
    const calls = sources(join(process.cwd(), "app/api"))
      .concat(sources(join(process.cwd(), "lib")))
      .flatMap((path) => fetchCalls(readFileSync(path, "utf8")).map((call) => ({ path, call })))
      .filter(({ call }) => /backendUrl\(/.test(call))

    expect(calls.length).toBeGreaterThan(30)
    expect(calls.filter(({ call }) => !/\bsignal\b/.test(call))).toEqual([])
  })
})
