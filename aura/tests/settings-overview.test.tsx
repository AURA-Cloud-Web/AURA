import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { useSession } from "next-auth/react"
import { beforeEach, expect, it, vi } from "vitest"

import SettingsHubPage from "@/app/settings/page"
import { jsonResponse, mockSessionValue } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn(), signOut: vi.fn() }))
vi.mock("next/navigation", () => ({
  usePathname: () => "/settings",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

beforeEach(() => mockSessionValue(useSession, "student"))

it("offers another try when part of the overview doesn't load", async () => {
  let up = false
  global.fetch = vi.fn(async (url) => {
    if (url !== "/api/calendar/status") return jsonResponse({ keys: { groq: { set: false }, gemini: { set: false } } })
    return up ? jsonResponse({ available: true, linked: true, scope: "calendar" }) : jsonResponse({}, 503)
  })
  render(<SettingsHubPage />)
  const retry = await screen.findByRole("button", { name: "Try again" })
  expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0)

  up = true
  fireEvent.click(retry)
  expect(await screen.findByText("Connected")).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument())
})
