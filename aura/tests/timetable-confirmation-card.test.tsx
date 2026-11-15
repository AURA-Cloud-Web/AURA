import { render, screen } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import { CalendarConfirmationCard } from "../components/features/chat-ui/CalendarConfirmationCard"

it("labels a timetable edit without offering a calendar sync", () => {
  render(<CalendarConfirmationCard action={{
    type: "confirmation_required", provider: "aura_timetable", action: "edit_timetable",
  }} onConfirm={vi.fn()} />)
  expect(screen.getByText("Apply timetable change?")).toBeInTheDocument()
  expect(screen.queryByText(/Google Calendar/)).not.toBeInTheDocument()
  expect(screen.getByRole("button", { name: "Confirm" })).toBeEnabled()
})
