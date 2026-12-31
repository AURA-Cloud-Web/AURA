import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { BookingCardItem } from "@/components/features/dashboard/BookingCardItem"
import type { AppointmentRecord } from "@/lib/chat-types"

afterEach(cleanup)

const booking = (fields: Partial<AppointmentRecord>) => ({
  booking_id: "b1", booking_type: "group_meeting", title: "Project talk", status: "pending_confirmation", revision: 1,
  organizer_erp_id: "S1", start_at: "2030-05-08T14:00:00+05:30", end_at: "2030-05-08T14:30:00+05:30",
  duration_minutes: 30, participants: [], ...fields,
}) as unknown as AppointmentRecord

const buttons = (fields: Partial<AppointmentRecord>, onAction = vi.fn(async () => true)) => {
  render(<BookingCardItem booking={booking(fields)} busy={false} onAction={onAction} onLoadAudit={async () => []} />)
  return screen.getAllByRole("button").map((button) => button.textContent?.trim()).filter((name) => name !== "History")
}

describe("booking card", () => {
  it("shows only what the viewer can do", () => {
    expect(buttons({ actions: ["confirm", "decline"] })).toEqual(["Confirm", "Decline"])
    cleanup()
    expect(buttons({ actions: ["reschedule", "cancel"] })).toEqual(["Reschedule", "Cancel"])
    cleanup()
    expect(buttons({ actions: [], status: "confirmed" })).toEqual([])
  })

  it("keeps its buttons with a backend that does not say", () => {
    expect(buttons({})).toEqual(["Confirm", "Reschedule", "Cancel"])
  })

  it("declines", () => {
    const onAction = vi.fn(async () => true)
    buttons({ actions: ["decline"], status: "confirmed" }, onAction)
    fireEvent.click(screen.getByRole("button", { name: "Decline" }))
    expect(onAction).toHaveBeenCalledWith("b1", "decline")
  })
})

it("distinguishes unavailable booking history from empty history", async () => {
  render(<BookingCardItem booking={booking({})} busy={false} onAction={vi.fn()} onLoadAudit={async () => { throw new Error("offline") }} />)
  fireEvent.click(screen.getByRole("button", { name: "History" }))
  expect((await screen.findByRole("alert")).textContent).toContain("Could not load history")
})
