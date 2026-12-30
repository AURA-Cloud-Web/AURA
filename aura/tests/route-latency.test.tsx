import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { RouteLatencyTable } from "@/components/features/dashboard/RouteLatencyTable"

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function reply(body: unknown, ok = true) {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok, json: async () => body })))
}

const row = { method: "GET", route: "/calendar/bookings", count: 40, p50_ms: 120, p95_ms: 4200, max_ms: 5000, errors: 1, budget_ms: 3000 }

describe("RouteLatencyTable", () => {
  it("shows p95 and says when a route is over budget", async () => {
    reply({ routes: [row, { ...row, route: "/history", p95_ms: 200 }] })
    render(<RouteLatencyTable />)
    expect(await screen.findByText("4.20 s")).toBeTruthy()
    expect(screen.getByText("200 ms")).toBeTruthy()
    expect(screen.getAllByText("(over budget)")).toHaveLength(1)
  })

  it("has an empty state and an error state", async () => {
    reply({ routes: [] })
    const { unmount } = render(<RouteLatencyTable />)
    expect(await screen.findByText("No requests in the last hour.")).toBeTruthy()
    unmount()
    reply({}, false)
    render(<RouteLatencyTable />)
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load")
  })
})

it("shows worker queue age and recent wait latency", async () => {
  reply({ routes: [row], chat_queue: { waiting: 2, oldest_ms: 1250, p95_ms: 540, samples: 20 } })
  render(<RouteLatencyTable />)
  const queue = await screen.findByText(/2 waiting on this worker/)
  expect(queue.textContent).toContain("Longest wait 1.25 s")
  expect(queue.textContent).toContain("540 ms across 20 recent waits")
})
