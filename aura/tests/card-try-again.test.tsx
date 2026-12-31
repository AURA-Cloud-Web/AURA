import { act, renderHook, waitFor } from "@testing-library/react"
import { useSession } from "next-auth/react"
import { beforeEach, expect, it, vi } from "vitest"

import { useAuraChat } from "@/hooks/use-aura-chat"
import { chatStorageKeys } from "@/lib/auth/chat-storage"
import { jsonResponse, sseResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

const decision = { taskId: "p1", planRevision: 2, planHash: "h", decision: "confirm" as const }
const sent = (url: string) =>
  vi.mocked(fetch).mock.calls.filter(([input, init]) => String(input) === url && init?.method === "POST").map(([, init]) => JSON.parse(init!.body as string))

beforeEach(() => {
  localStorage.clear()
  vi.mocked(useSession).mockReturnValue({
    data: { user: { name: "A", email: "a@dau.ac.in", erpId: "A", role: "student" }, expires: "2099-01-01" },
    status: "authenticated",
    update: vi.fn(),
  })
})

it("presses the same button again on Try again, and never stores it", async () => {
  let up = false
  global.fetch = vi.fn(async (input) => {
    if (String(input) !== "/api/chat") return jsonResponse({ threads: [], profile: null })
    return up ? sseResponse([{ type: "text-delta", delta: "Confirmed." }]) : new Response("{}", { status: 500 })
  })
  const { result } = renderHook(() => useAuraChat())
  await waitFor(() => expect(result.current.hasHydrated).toBe(true))
  await act(async () => result.current.handleSendMessage("Confirm calendar plan", { calendarAction: decision }))
  await waitFor(() => expect(result.current.loading).toBe(false))

  up = true
  await act(async () => result.current.handleRegenerate())
  await waitFor(() => expect(result.current.messages.at(-1)?.content).toContain("Confirmed."))
  const questions = sent("/api/chat")
  expect(questions.length).toBeGreaterThan(1)
  for (const body of questions) expect(body.calendarAction).toEqual(decision)

  await waitFor(() => expect(localStorage.getItem(chatStorageKeys("account:A").threads)).toContain("Confirm calendar plan"))
  expect(localStorage.getItem(chatStorageKeys("account:A").threads)).not.toContain("calendar_decision")
  expect(JSON.stringify(sent("/api/auth/history"))).not.toContain("calendar_decision")
})

it("asks an ordinary question again without a button", async () => {
  global.fetch = vi.fn(async (input) =>
    String(input) === "/api/chat" ? sseResponse([{ type: "text-delta", delta: "Hi." }]) : jsonResponse({ threads: [], profile: null }))
  const { result } = renderHook(() => useAuraChat())
  await waitFor(() => expect(result.current.hasHydrated).toBe(true))
  await act(async () => result.current.handleSendMessage("Hello"))
  await act(async () => result.current.handleRegenerate())
  await waitFor(() => expect(sent("/api/chat")).toHaveLength(2))
  expect(sent("/api/chat")[1].calendarAction).toBeUndefined()
})

it("keeps the original answer when regeneration fails", async () => {
  let fail = false
  global.fetch = vi.fn(async input => String(input) !== "/api/chat" ? jsonResponse({ threads: [], profile: null })
    : fail ? new Response("{}", { status: 500 }) : sseResponse([{ type: "text-delta", delta: "Original reply" }]))
  const { result } = renderHook(useAuraChat)
  await waitFor(() => expect(result.current.hasHydrated).toBe(true))
  await act(async () => result.current.handleSendMessage("Question"))
  fail = true
  await act(async () => result.current.handleRegenerate())
  await waitFor(() => expect(result.current.loading).toBe(false))
  expect(result.current.messages.at(-1)?.content).toBe("Original reply")
})
