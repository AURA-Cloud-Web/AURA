import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { useSession } from "next-auth/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { SignedInDevices } from "@/components/features/settings/SignedInDevices"
import { describeDevice } from "@/lib/auth/device"
import { authOptions } from "@/lib/auth/options"
import { jsonResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

const update = vi.fn(async () => null)
const now = new Date().toISOString()
const laptop = { id: "a", device: "Chrome on Windows", current: true, signed_in_at: now, last_seen_at: now }
const phone = { id: "b", device: "Safari on iPhone", current: false, signed_in_at: now, last_seen_at: now }

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(useSession).mockReturnValue({ data: null, status: "authenticated", update } as never)
})

describe("signed-in devices", () => {
  it("lists them, and signs out the one that was picked", async () => {
    let list = [laptop, phone]
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") list = [laptop]
      return jsonResponse({ devices: list, named: true })
    })
    global.fetch = fetchMock as never
    render(<SignedInDevices />)
    expect(await screen.findByText("This device")).toBeInTheDocument()
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Sign out Safari on iPhone" })) })
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)?.[1]?.body))).toEqual({ id: "b" })
    expect(screen.queryByText("Safari on iPhone")).not.toBeInTheDocument()
    expect(update).not.toHaveBeenCalled()
  })

  it("names a session from before the list existed, once", async () => {
    let calls = 0
    global.fetch = vi.fn(async () => jsonResponse({ devices: [], named: ++calls > 1 })) as never
    render(<SignedInDevices />)
    await waitFor(() => expect(calls).toBe(2))
    expect(update).toHaveBeenCalledExactlyOnceWith({ nameSession: true })
  })

  it("describes a browser without keeping its whole user agent", () => {
    expect(describeDevice("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36 Edg/140.0")).toBe("Edge on Windows")
    expect(describeDevice("Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36")).toBe("Chrome on Android")
    expect(describeDevice("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.0 Mobile/15E148 Safari/604.1")).toBe("Safari on iPhone")
    expect(describeDevice(undefined)).toBe("Unknown browser")
  })
})

describe("the session itself", () => {
  const jwt = authOptions.callbacks!.jwt!
  const read = (sessionId: string) => jwt({
    token: { email: "devices@dau.ac.in", role: "student", erpId: "S1", sessionId }, user: undefined, account: null,
  } as never)

  it("ends when its own device was signed out, and leaves the person's other sessions alone", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {})
    global.fetch = vi.fn(async (url: string) =>
      String(url).includes("session=ended") ? jsonResponse({}, 404) : jsonResponse({ role: "student", erp_id: "S1" })) as never
    await expect(read("ended")).rejects.toThrow(/Session ended/)
    expect((await read("open")).erpId).toBe("S1")
  })

  it("gets a name when somebody signs in", async () => {
    const token = await jwt({ token: { email: "new@dau.ac.in" }, user: { id: "1", email: "new@dau.ac.in", role: "student", erpId: "S2" }, account: null } as never)
    expect(token.sessionId).toMatch(/^[0-9a-f-]{36}$/)
  })
})
