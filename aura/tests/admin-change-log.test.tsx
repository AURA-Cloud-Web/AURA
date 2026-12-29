import { act, fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { AdminChangeLog } from "@/components/features/dashboard/AdminChangeLog"
import { jsonResponse } from "./helpers/test-utils"

const change = (id: number) => ({
  id, at: "2026-12-29T05:00:00Z", actor: "ADM1", action: "gave role", target: `FAC${id}`, detail: "registrar",
})
const intact = { intact: true, broken_at: null, total: 3, unchecked: 0 }

describe("admin change log", () => {
  it("shows who changed what, and older entries on request", async () => {
    global.fetch = vi.fn(async (url: string) =>
      jsonResponse({ changes: url.includes("before=2") ? [change(1)] : [change(3), change(2)], check: intact })) as never
    render(<AdminChangeLog />)
    expect(await screen.findByText("FAC3")).toBeInTheDocument()
    expect(screen.getByText(/nobody has altered the 3 entries/)).toBeInTheDocument()
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Older changes" })) })
    expect(screen.getByText("FAC1")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Older changes" })).not.toBeInTheDocument()
  })

  it("warns when an entry was altered", async () => {
    global.fetch = vi.fn(async () =>
      jsonResponse({ changes: [change(1)], check: { ...intact, intact: false, broken_at: 1 } })) as never
    render(<AdminChangeLog />)
    expect(await screen.findByRole("alert")).toHaveTextContent("Entry #1 was altered or removed")
  })
})
