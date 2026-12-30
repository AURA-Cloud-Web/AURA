import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"

import { CalendarFailuresPanel } from "@/components/features/dashboard/CalendarFailuresPanel"
import { jsonResponse } from "./helpers/test-utils"

const failure = {
  id: 7, erp_id: "202401001", course: "CT303", removing: false, attempts: 4,
  error: "HTTP 403", failed_at: "2026-12-27T02:00:00+00:00",
}
let failures = [failure]
const fetchMock = vi.fn()

beforeEach(() => {
  failures = [failure]
  fetchMock.mockReset().mockImplementation(async (_url: string, init?: RequestInit) => {
    if (init?.method !== "POST") return jsonResponse({ total: failures.length, failures })
    failures = []
    return jsonResponse({ queued: true })
  })
  global.fetch = fetchMock
})

it("lists what failed and hands one back to the queue", async () => {
  render(<CalendarFailuresPanel />)
  expect(await screen.findByText("CT303 for 202401001")).toBeInTheDocument()
  expect(screen.getByText(/tried 4 times\. HTTP 403/)).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: "Try again: CT303 for 202401001" }))
  expect(await screen.findByText("No failed syncs.")).toBeInTheDocument()
  expect(fetchMock).toHaveBeenCalledWith("/api/admin/calendar-failures/7/retry", { method: "POST" })
})

it("keeps the row when the server says no", async () => {
  render(<CalendarFailuresPanel />)
  const dismiss = await screen.findByRole("button", { name: "Dismiss: CT303 for 202401001" })
  fetchMock.mockResolvedValueOnce(jsonResponse({ error: "Backend unavailable" }, 502))
  fireEvent.click(dismiss)
  expect(dismiss).toBeDisabled()
  await waitFor(() => expect(dismiss).toBeEnabled())
  expect(screen.getByText("CT303 for 202401001")).toBeInTheDocument()
})
