import { act, fireEvent, render, screen } from "@testing-library/react"
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest"

import { POST } from "@/app/api/client-errors/route"
import { ErrorReportsPanel } from "@/components/features/dashboard/ErrorReportsPanel"
import { watchForErrors } from "@/lib/error-watch"
import { jsonResponse } from "./helpers/test-utils"

const fetchMock = vi.fn()
const sent = () => fetchMock.mock.calls.map(([, init]) => JSON.parse(init.body))

beforeEach(() => {
  fetchMock.mockReset().mockImplementation(async () => new Response(null, { status: 204 }))
  global.fetch = fetchMock as never
})

describe("errors in the browser", () => {
  beforeAll(() => watchForErrors())
  const raise = (error: unknown) => window.dispatchEvent(new ErrorEvent("error", { error }))

  it("reports each kind once, without the query string, and leaves out what isn't AURA's", () => {
    window.history.replaceState(null, "", "/dashboard?q=secret")
    raise(new TypeError("x is undefined"))
    raise(new TypeError("x is undefined"))
    raise(new Error("ResizeObserver loop completed with undelivered notifications."))
    raise(Object.assign(new Error("masked"), { digest: "123" }))
    raise(Object.assign(new Error("theirs"), { stack: "at f (chrome-extension://abc/x.js:1:1)" }))
    expect(sent()).toHaveLength(1)
    expect(sent()[0]).toMatchObject({ kind: "TypeError", message: "x is undefined", page: "/dashboard" })

    for (let i = 0; i < 20; i++) raise(new Error(`different ${i}`))
    expect(sent()).toHaveLength(5)
  })
})

describe("POST /api/client-errors", () => {
  const post = (body: unknown, site = "same-origin") =>
    POST(new Request("http://localhost/api/client-errors", {
      method: "POST", headers: { "sec-fetch-site": site }, body: JSON.stringify(body),
    }))
  const report = { kind: "TypeError", message: "x", page: "/", stack: "" }

  it("passes on a report from AURA's own pages and nothing else", async () => {
    expect((await post(report)).status).toBe(204)
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/internal\/errors$/)
    expect(sent()[0]).toEqual({ source: "browser", kind: "TypeError", message: "x", location: "/", stack: "" })
    expect((await post(report, "cross-site")).status).toBe(403)
    expect((await post({ kind: "x" })).status).toBe(400)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("does not fail when the backend is down", async () => {
    fetchMock.mockRejectedValue(new Error("down"))
    expect((await post(report)).status).toBe(204)
  })
})

describe("the admin's list", () => {
  it("shows a group and takes it off once fixed", async () => {
    fetchMock.mockImplementation(async (url: string) =>
      jsonResponse(url.endsWith("/resolve") ? { resolved: true } : {
        collecting: true,
        errors: [{
          fingerprint: "f1", source: "server", kind: "ValueError", message: "[chat] failed for %s", occurrences: 3,
          location: "api/chat.py in ask", stack: "api/chat.py:10 in ask", last_request_id: "req-12345",
          first_seen: "2026-12-27T01:00:00Z", last_seen: "2026-12-27T02:00:00Z",
        }],
      }))
    render(<ErrorReportsPanel />)
    expect(await screen.findByText("ValueError: [chat] failed for %s")).toBeInTheDocument()
    expect(screen.getByText(/Backend · 3 times/)).toBeInTheDocument()
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Fixed" })) })
    expect(screen.getByText("No open errors.")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenLastCalledWith("/api/admin/errors/f1/resolve", { method: "POST" })
  })
})
