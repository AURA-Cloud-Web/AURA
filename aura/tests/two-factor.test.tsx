import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { signIn, useSession } from "next-auth/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { TwoFactorReset } from "@/components/features/dashboard/TwoFactorReset"
import { TwoFactorSettings } from "@/components/features/settings/TwoFactorSettings"
import { jsonResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ signIn: vi.fn(), useSession: vi.fn() }))

const update = vi.fn(async () => null)

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(useSession).mockReturnValue({ data: null, status: "authenticated", update } as never)
})

describe("two-factor settings", () => {
  it("turns on after a code from the app, keeps this session signed in, and shows the recovery codes once", async () => {
    let enabled = false
    global.fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/setup")) return jsonResponse({ secret: "ABCDEFGH", uri: "otpauth://totp/AURA:x?secret=ABCDEFGH" })
      if (url.endsWith("/enable")) {
        if (JSON.parse(String(init?.body)).code !== "123456") return jsonResponse({ error: "That code didn't work." }, 400)
        enabled = true
        return jsonResponse({ recovery_codes: ["AAAA-BBBB-CCCC"], ticket: "signed" })
      }
      return jsonResponse({ available: true, enabled, recovery_codes_left: enabled ? 10 : 0, just_signed_in: true })
    }) as never

    render(<TwoFactorSettings />)
    fireEvent.click(await screen.findByRole("button", { name: "Set up two-factor login" }))
    const field = await screen.findByLabelText("Code from your authenticator app")
    expect(screen.getByText("ABCD EFGH")).toBeInTheDocument()

    const send = async (code: string) => {
      fireEvent.change(field, { target: { value: code } })
      await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Turn on" })) })
    }
    await send("12")
    expect(field).toHaveAccessibleDescription("Enter the 6 digits from your app.")
    await send("000000")
    expect(field).toHaveAccessibleDescription("That code didn't work.")
    expect(update).not.toHaveBeenCalled()

    await send("123456")
    expect(update).toHaveBeenCalledWith({ twoFactorTicket: "signed" })
    expect(screen.getByText("AAAA-BBBB-CCCC")).toBeInTheDocument()
    await waitFor(() => expect(screen.getByText("On")).toBeInTheDocument())
    fireEvent.click(screen.getByRole("button", { name: "I saved them" }))
    expect(screen.queryByText("AAAA-BBBB-CCCC")).not.toBeInTheDocument()
  })

  it("asks for Google again first when the sign-in is not recent", async () => {
    global.fetch = vi.fn(async () =>
      jsonResponse({ available: true, enabled: false, recovery_codes_left: 0, just_signed_in: false }))
    render(<TwoFactorSettings />)
    fireEvent.click(await screen.findByRole("button", { name: "Sign in again to set up" }))
    expect(signIn).toHaveBeenCalledWith("google", { callbackUrl: "/settings/security" })
    expect(screen.queryByRole("button", { name: "Set up two-factor login" })).not.toBeInTheDocument()
  })

  it("lets an admin turn it off for someone, after asking once", async () => {
    global.fetch = vi.fn(async () => jsonResponse({ status: "reset" }))
    render(<TwoFactorReset />)
    fireEvent.change(screen.getByLabelText("Email of the person"), { target: { value: "x@dau.ac.in" } })
    fireEvent.click(screen.getByRole("button", { name: "Turn it off" }))
    expect(global.fetch).not.toHaveBeenCalled()
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Yes, turn it off" })) })
    expect(global.fetch).toHaveBeenCalledExactlyOnceWith("/api/admin/users/two-factor/reset",
      expect.objectContaining({ body: JSON.stringify({ email: "x@dau.ac.in" }) }))
  })

  it("says so when the server can't offer it", async () => {
    global.fetch = vi.fn(async () => jsonResponse({ available: false, enabled: false, recovery_codes_left: 0 }))
    render(<TwoFactorSettings />)
    expect(await screen.findByText(/isn't available on this server yet/)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /Set up/ })).not.toBeInTheDocument()
  })
})
