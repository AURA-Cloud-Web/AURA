import { QueryTraceDashboard } from "@/components/features/dashboard/QueryTraceDashboard"
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { BugReportsDashboard } from "@/components/features/dashboard/BugReportsDashboard"
import { SharedEventsPanel } from "@/components/features/dashboard/SharedEventsPanel"

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function report(id: number, status = "open") {
  return {
    id, status, erp_id: "202401001", role: "student", query_text: `Report ${id}`, has_screenshot: false,
    category: "other", created_at: "2026-12-01T10:00:00Z", updated_at: null, resolved_at: null, resolved_by: null,
  }
}

describe("bug report board", () => {
  it("loads each status in pages and reaches the oldest report", async () => {
    const open = Array.from({ length: 45 }, (_, n) => report(45 - n))
    const asked: string[] = []
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      if (init?.method === "PATCH") return Response.json({ ...report(45), status: "in_progress" })
      const url = new URL(input, "http://x")
      if (url.pathname === "/api/admin/errors") return Response.json({ errors: [] })
      if (url.pathname === "/api/admin/calendar-failures") return Response.json({ total: 0, failures: [] })
      asked.push(url.search)
      const rows = url.searchParams.get("status") === "open" ? open : []
      const offset = Number(url.searchParams.get("offset"))
      return Response.json({ total: rows.length, reports: rows.slice(offset, offset + Number(url.searchParams.get("limit"))) })
    }))
    render(<BugReportsDashboard />)
    await screen.findByText("Report 45")
    expect(asked).toHaveLength(3)
    expect(screen.queryByText("Report 1")).toBeNull()

    fireEvent.click(screen.getByRole("button", { name: "Load more (25 left)" }))
    fireEvent.click(await screen.findByRole("button", { name: "Load more (5 left)" }))
    await screen.findByText("Report 1")
    expect(screen.queryByRole("button", { name: /Load more/ })).toBeNull()

    // Moving a card changes both counts at once.
    fireEvent.click(screen.getAllByRole("button", { name: "In progress" })[0])
    await waitFor(() => expect(screen.getByText("44")).toBeTruthy())
    expect(screen.getAllByText("Report 45")).toHaveLength(1)
  })

  it("searches, filters, and moves several reports at once", async () => {
    const asked: URLSearchParams[] = []
    const moves: unknown[] = []
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        moves.push(JSON.parse(String(init.body)))
        return Response.json({ moved: [1, 2] })
      }
      const url = new URL(input, "http://x")
      if (url.pathname === "/api/admin/errors") return Response.json({ errors: [] })
      asked.push(url.searchParams)
      const rows = url.searchParams.get("status") === "open" && url.searchParams.get("q") !== "nothing" ? [report(1), report(2)] : []
      return Response.json({ total: rows.length, reports: rows })
    }))
    render(<BugReportsDashboard />)
    await screen.findByText("Report 1")

    fireEvent.change(screen.getByLabelText("Reported by"), { target: { value: "student" } })
    fireEvent.change(screen.getByLabelText("Search reports"), { target: { value: " wifi " } })
    await waitFor(() => expect(asked.at(-1)?.get("q")).toBe("wifi"))
    expect(asked.at(-1)?.get("role")).toBe("student")

    fireEvent.click(await screen.findByLabelText("Select all shown in Open"))
    const bar = screen.getByRole("group", { name: "Selected reports" })
    expect(bar.textContent).toContain("2 selected")
    fireEvent.click(within(bar).getByRole("button", { name: "Resolved" }))
    await waitFor(() => expect(moves).toEqual([{ ids: [1, 2], status: "resolved" }]))
    await waitFor(() => expect(screen.queryByRole("group", { name: "Selected reports" })).toBeNull())

    fireEvent.change(screen.getByLabelText("Search reports"), { target: { value: "nothing" } })
    await screen.findByText("No reports match these filters.")
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }))
    await screen.findByText("Report 1")
    expect(asked.at(-1)?.has("role")).toBe(false)
  })
})

describe("shared events", () => {
  it("adds the next page and keeps both pages when the list reloads", async () => {
    const event = (n: number) => ({
      event_id: `ev-${n}`, title: `Event ${n}`, category: "seminar", visibility: "university", status: "SCHEDULED",
      start_at: "2026-12-30T10:00:00+05:30", end_at: "2026-12-30T11:00:00+05:30",
    })
    const all = Array.from({ length: 101 }, (_, n) => event(n))
    const urls: string[] = []
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      urls.push(input)
      const params = new URL(input, "http://x").searchParams
      const offset = Number(params.get("offset") ?? 0)
      const limit = Number(params.get("limit") ?? 100)
      return Response.json({
        events: all.slice(offset, offset + limit),
        next_offset: offset + limit < all.length ? offset + limit : null,
      })
    }))
    render(<SharedEventsPanel />)
    fireEvent.click(await screen.findByRole("button", { name: "Load more" }))
    await screen.findByText("Event 100")
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull()
    window.dispatchEvent(new Event("aura:calendar-bookings-changed"))
    await waitFor(() => expect(urls.at(-1)).toBe("/api/calendar/shared-events?limit=101"))
    expect(screen.getByText("Event 100")).toBeTruthy()
  })
})

it("distinguishes API attempts from the final answer in the admin query trace", async () => {
  const item = {
    ...report(1, "passed"), id: "trace-123", sources_count: 0,
    diagnostics: {
      answer_provider: "groq",
      searches: [{ rewritten: 1, recovered: 1, lexical: 4, dense: 3, original: 2, fused: 6,
        ranked: 6, selected: 2, word_misses: 4, low_scores: 0, unscored: 0 }],
      attempts: [
        { provider: "gemini", model: "model-a", tier: "answer", outcome: "http_503" },
        { provider: "groq", model: "model-b", tier: "answer", outcome: "completed" },
      ],
    },
  }
  vi.stubGlobal("fetch", vi.fn(async (input: string) =>
    Response.json(input.includes("/stats") ? {} : { items: [item], total: 1, pages: 1 }),
  ))
  render(<QueryTraceDashboard />)
  expect(await screen.findByText(/Tried Gemini \+ Groq/)).toBeInTheDocument()
  expect(screen.getByText("Answered by Groq")).toBeInTheDocument()
  fireEvent.click(screen.getByText("Report 1"))
  expect(await screen.findByText(/Gemini model-a, answer: http 503/)).toBeInTheDocument()
  expect(screen.getByText(/Groq model-b, answer: completed/)).toBeInTheDocument()
  expect(screen.getByText(/Recovered from original question/)).toBeInTheDocument()
  expect(screen.getByText(/Ranked 6 · Selected 2/)).toBeInTheDocument()
})

it("cancels old admin requests and displays only the new window's answer budget", async () => {
  const pending: { url: string; signal: AbortSignal; finish: (response: Response) => void }[] = []
  vi.stubGlobal("fetch", vi.fn((url: string, init: RequestInit) =>
    new Promise<Response>((finish) => pending.push({ url, signal: init.signal!, finish }))))
  render(<QueryTraceDashboard />)
  await waitFor(() => expect(pending).toHaveLength(2))
  fireEvent.change(screen.getByLabelText("Query time range"), { target: { value: "720" } })
  await waitFor(() => expect(pending).toHaveLength(4))
  expect(pending.slice(0, 2).every((req) => req.signal.aborted)).toBe(true)
  for (const req of pending.slice(2)) {
    expect(req.url).toContain("hours=720")
    req.finish(Response.json(req.url.includes("/stats") ? {
      total_queries: 100, passed_count: 94, failed_count: 6, pass_rate: 94,
      answer_budget: { target_percent: 95, eligible: 100, allowed: 5, misses: 6, remaining: -1 },
    } : { items: [], total: 0, pages: 1 }))
  }
  expect(await screen.findByText(/Over budget by 1/)).toBeVisible()
})

it("restores admin dropdowns without storing the search query", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ items: [], total: 0, pages: 1 })))
  render(<QueryTraceDashboard />)
  const status = screen.getByLabelText("Query status")
  const search = screen.getByLabelText("Search queries")
  fireEvent.change(status, { target: { value: "failed" } })
  fireEvent.change(search, { target: { value: "private question" } })
  fireEvent.click(screen.getByRole("button", { name: "Save filters" }))
  const key = "aura:query-traces:filters:v1"
  expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual({ hours: 24, statusFilter: "failed", stageFilter: "all" })
  fireEvent.change(status, { target: { value: "all" } })
  fireEvent.click(screen.getByRole("button", { name: "Restore filters" }))
  expect(status).toHaveValue("failed")
  expect(search).toHaveValue("")
  sessionStorage.removeItem(key)
  await screen.findByText("No queries in this time period.")
})
