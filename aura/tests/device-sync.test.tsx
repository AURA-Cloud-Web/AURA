import { act, cleanup, renderHook, screen, render, fireEvent, waitFor } from "@testing-library/react"
import { useSession } from "next-auth/react"
import { toast, Toaster } from "sonner"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { DeleteChatsDialog } from "@/components/features/chat-ui/DeleteChatsDialog"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { chatStorageKeys } from "@/lib/auth/chat-storage"
import type { StudentProfile } from "@/lib/chat-types"
import { jsonResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

interface Chat { id: string; title: string; updatedAt: number; messages: { role: string; content: string }[] }
const chat = (id: string, updatedAt: number): Chat => ({ id, title: id, updatedAt, messages: [{ role: "user", content: `About ${id}` }] })
const KEYS = chatStorageKeys("account:A")

/** One account on the server, as history_routes.py and personal_profile_routes.py keep it. */
let account: { threads: Chat[]; deletedIds: string[]; clearedAt: number; profile: StudentProfile | null }
let down: string[]

/** Swaps this browser's storage, to act as another device of the same person. */
function onDevice(stored: Record<string, unknown>) {
  cleanup()
  localStorage.clear()
  for (const [key, value] of Object.entries(stored)) localStorage.setItem(key, JSON.stringify(value))
  return renderHook(() => useAuraChat()).result
}
const comeBack = async (minutes: number) => {
  vi.spyOn(Date, "now").mockReturnValue(Date.now() + minutes * 60_000)
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")) })
}
const calls = (method: string, url: string) =>
  vi.mocked(fetch).mock.calls.filter(([input, init]) => String(input) === url && (init?.method ?? "GET") === method)

beforeEach(() => {
  toast.dismiss()
  account = { threads: [], deletedIds: [], clearedAt: 0, profile: null }
  down = []
  vi.mocked(useSession).mockReturnValue({
    data: { user: { name: "Google Name", email: "a@dau.ac.in", erpId: "A", role: "student" }, expires: "2099-01-01" },
    status: "authenticated",
    update: vi.fn(),
  })
  global.fetch = vi.fn(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (down.includes(`${method} ${url}`)) return new Response(null, { status: 503 })
    const body = init?.body ? JSON.parse(init.body as string) : {}
    if (url === "/api/auth/history") {
      if (method === "PATCH") {
        account.deletedIds = [...account.deletedIds, ...(body.deletedIds ?? [])].filter((id) => !(body.restoredIds ?? []).includes(id))
        account.clearedAt = Math.max(account.clearedAt, body.clearedAt ?? 0)
      }
      const newest = new Map<string, Chat>()
      for (const t of [...account.threads, ...(method === "POST" ? (body.threads as Chat[]) : [])]) {
        if (!newest.has(t.id) || t.updatedAt >= newest.get(t.id)!.updatedAt) newest.set(t.id, t)
      }
      const all = [...newest.values()].sort((a, b) => b.updatedAt - a.updatedAt)
      account.threads = all.filter((t) => !account.deletedIds.includes(t.id) && !(account.clearedAt && t.updatedAt <= account.clearedAt))
      const { threads, deletedIds, clearedAt } = account
      return jsonResponse({ threads, deletedIds, clearedAt })
    }
    if (url === "/api/profile/personal") {
      if (method === "PUT" && !(body.onlyFirst && account.profile)) account.profile = body.profile
      return jsonResponse({ profile: account.profile })
    }
    return jsonResponse({})
  })
})
afterEach(() => vi.restoreAllMocks())

describe("profile", () => {
  const named = (name: string): StudentProfile => ({ name, program: "", year: "", interests: "" })

  it("shows a name changed on the laptop on the phone, also when the app was left open", async () => {
    account.profile = named("Old")
    const phone = onDevice({ [KEYS.profile]: named("Old on phone") })
    await waitFor(() => expect(phone.current.studentProfile.name).toBe("Old"))

    account.profile = named("New")
    await comeBack(5)
    await waitFor(() => expect(phone.current.studentProfile.name).toBe("New"))
    expect(JSON.parse(localStorage.getItem(KEYS.profile)!).name).toBe("New")
  })

  it("saves to the account, and says so when it can't", async () => {
    const laptop = onDevice({})
    await waitFor(() => expect(laptop.current.hasHydrated).toBe(true))
    await act(() => laptop.current.saveProfile(named("Asha")))
    expect(account.profile?.name).toBe("Asha")

    down = ["PUT /api/profile/personal"]
    await expect(act(() => laptop.current.saveProfile(named("Lost")))).rejects.toThrow()
    expect(laptop.current.studentProfile.name).toBe("Asha")
  })

  it("moves a name from before profiles were shared to the account, without replacing one", async () => {
    onDevice({ [KEYS.profile]: named("Laptop") })
    await waitFor(() => expect(account.profile?.name).toBe("Laptop"))
    const phone = onDevice({ [KEYS.profile]: named("Phone") })
    await waitFor(() => expect(phone.current.studentProfile.name).toBe("Laptop"))
    expect(account.profile?.name).toBe("Laptop")
  })

  it("does not let an answer that was on its way undo a change", async () => {
    let answer: (response: Response) => void = () => {}
    const server = vi.mocked(fetch).getMockImplementation()!
    vi.mocked(fetch).mockImplementation((input, init) =>
      String(input) === "/api/profile/personal" && !init?.method
        ? new Promise<Response>((resolve) => { answer = resolve }) : server(input, init))
    const laptop = onDevice({})
    await waitFor(() => expect(calls("GET", "/api/profile/personal")).toHaveLength(1))
    await act(() => laptop.current.saveProfile(named("New")))
    await act(async () => answer(jsonResponse({ profile: named("Old") })))
    expect(laptop.current.studentProfile.name).toBe("New")
  })
})

describe("deleted chats", () => {
  it("removes a chat on the phone that was deleted on the laptop", async () => {
    account.threads = [chat("gone", 2), chat("keep", 1)]
    const phone = onDevice({ [KEYS.threads]: [chat("gone", 2), chat("keep", 1)] })
    await waitFor(() => expect(phone.current.activeThreadId).toBe("gone"))
    account.threads = [chat("keep", 1)]
    account.deletedIds = ["gone"]
    await comeBack(5)
    await waitFor(() => expect(phone.current.threads.map((t) => t.id)).toEqual(["keep"]))
    expect(phone.current.activeThreadId).toBe("keep")
    expect(phone.current.messages[0].content).toBe("About keep")
  })

  it("uploads nothing until the saved chats are loaded, and tries that again by itself", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      account.threads = [chat("old", 1)]
      down = ["GET /api/auth/history"]
      const phone = onDevice({ [KEYS.threads]: [chat("asked here", 5)] })
      await act(() => vi.advanceTimersByTimeAsync(1_000))
      act(() => phone.current.startNewChat())
      expect(calls("POST", "/api/auth/history")).toHaveLength(0)

      down = []
      await act(() => vi.advanceTimersByTimeAsync(3_000))
      expect(phone.current.threads.map((t) => t.id)).toEqual(["asked here", "old"])
      expect(calls("POST", "/api/auth/history")).toHaveLength(1)
      expect(account.threads.map((t) => t.id).sort()).toEqual(["asked here", "old"])
    } finally {
      vi.useRealTimers()
    }
  })

  it("says so when the saved chats can't be loaded, with a way to try again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      account.threads = [chat("old", 1)]
      down = ["GET /api/auth/history"]
      const phone = onDevice({})
      render(<Toaster />)
      await act(() => vi.advanceTimersByTimeAsync(72_000))
      expect(await screen.findByText(/saved chats could not be loaded/)).toBeTruthy()
      down = []
      await act(async () => { fireEvent.click(screen.getByText("Try again")) })
      await waitFor(() => expect(phone.current.threads.map((t) => t.id)).toEqual(["old"]))
    } finally {
      vi.useRealTimers()
    }
  })

  it("does not upload again when the account has everything", async () => {
    account.threads = [chat("a", 2)]
    const phone = onDevice({ [KEYS.threads]: [chat("a", 2)] })
    await waitFor(() => expect(calls("GET", "/api/auth/history")).toHaveLength(1))
    await waitFor(() => expect(phone.current.threads).toHaveLength(1))
    expect(calls("POST", "/api/auth/history")).toHaveLength(0)
  })

  it("sends a deletion again on the next visit when the account could not be reached", async () => {
    account.threads = [chat("private", 2), chat("other", 1)]
    let phone = onDevice({})
    render(<Toaster />)
    await waitFor(() => expect(phone.current.threads).toHaveLength(2))
    down = ["PATCH /api/auth/history", "POST /api/auth/history"]
    act(() => phone.current.deleteThread("private"))
    expect(await screen.findByText(/on this device only for now/, {}, { timeout: 3_000 })).toBeTruthy()
    expect(account.threads.map((t) => t.id)).toContain("private")

    down = []
    const stored = { [KEYS.threads]: [chat("other", 1)], [KEYS.unsentDeletions]: JSON.parse(localStorage.getItem(KEYS.unsentDeletions)!) }
    phone = onDevice(stored)
    await waitFor(() => expect(account.deletedIds).toEqual(["private"]))
    await waitFor(() => expect(phone.current.threads.map((t) => t.id)).toEqual(["other"]))
    await waitFor(() => expect(localStorage.getItem(KEYS.unsentDeletions)).toBeNull())
  })

  it("tells the account about a deletion and its undo, in that order", async () => {
    render(<Toaster />)
    account.threads = [chat("slip", 2), chat("keep", 1)]
    const laptop = onDevice({})
    render(<Toaster />)
    await waitFor(() => expect(laptop.current.threads).toHaveLength(2))
    act(() => laptop.current.deleteThread("slip"))
    await waitFor(() => expect(account.deletedIds).toEqual(["slip"]))
    const undo = await screen.findByRole("button", { name: "Undo" })
    await act(async () => { fireEvent.click(undo) })
    await waitFor(() => expect(account.threads.map((t) => t.id)).toEqual(["slip", "keep"]))
    expect(account.deletedIds).toEqual([])
    expect(laptop.current.threads.map((t) => t.id)).toEqual(["slip", "keep"])
  })

  it("deletes all chats on every device, with what AURA remembers", async () => {
    account.threads = [chat("one", 2), chat("two", 1)]
    const laptop = onDevice({})
    await waitFor(() => expect(laptop.current.threads).toHaveLength(2))
    await act(() => laptop.current.deleteAllThreads())
    expect(laptop.current.threads).toEqual([])
    expect(laptop.current.messages).toEqual([])
    expect(account.threads).toEqual([])
    expect(calls("DELETE", "/api/memory?all=1")).toHaveLength(1)

    // The phone also has an old chat that the account never kept.
    const phone = onDevice({ [KEYS.threads]: [chat("one", 2), chat("only here", 1)] })
    await waitFor(() => expect(phone.current.threads).toEqual([]))
    expect(phone.current.activeThreadId).toBeNull()
  })

  it("keeps everything when the server can't delete", async () => {
    account.threads = [chat("one", 1)]
    const laptop = onDevice({})
    await waitFor(() => expect(laptop.current.threads).toHaveLength(1))
    down = ["PATCH /api/auth/history"]
    await expect(act(() => laptop.current.deleteAllThreads())).rejects.toThrow()
    expect(laptop.current.threads).toHaveLength(1)
    expect(calls("DELETE", "/api/memory?all=1")).toHaveLength(0)
  })
})

it("asks before deleting, and stays open if it fails", async () => {
  const onClose = vi.fn()
  const onDelete = vi.fn().mockRejectedValueOnce(new Error()).mockResolvedValueOnce(undefined)
  render(<><Toaster /><DeleteChatsDialog onAccount onDelete={onDelete} onClose={onClose} /></>)
  expect(onDelete).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole("button", { name: "Delete all" }))
  expect(await screen.findByText(/Could not delete your chats/)).toBeInTheDocument()
  expect(onClose).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole("button", { name: "Delete all" }))
  await waitFor(() => expect(onClose).toHaveBeenCalled())
})
