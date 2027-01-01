import { act, renderHook, waitFor } from "@testing-library/react"
import { StrictMode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"
import { useAuraChat } from "../hooks/use-aura-chat"
import { chatStorageKeys } from "../lib/auth/chat-storage"
import { jsonResponse, mockSessionValue, sseResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

const mockGuestSession = () => mockSessionValue(useSession, null)
const sse = sseResponse

describe("chat memory regressions", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
  })

  it("preserves fetched threads when a pending reply completes under StrictMode", async () => {
    mockSessionValue(useSession, "student", { email: "history@dau.ac.in", erpId: "S1" })
    let deliverHistory: (response: Response) => void = () => {}
    let deliverChat: (response: Response) => void = () => {}
    const history = new Promise<Response>((resolve) => { deliverHistory = resolve })
    const reply = new Promise<Response>((resolve) => { deliverChat = resolve })
    vi.mocked(global.fetch).mockImplementation(async (url, init) => {
      if (url === "/api/auth/history" && init?.method !== "POST") return (await history).clone()
      if (url === "/api/chat") return reply
      return jsonResponse({})
    })
    const { result } = renderHook(() => useAuraChat(), { wrapper: StrictMode })
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))

    let sending: Promise<void>
    await act(async () => { sending = result.current.handleSendMessage("New question") })
    await act(async () => {
      deliverHistory(Response.json({
        threads: [{ id: "server-thread", title: "Saved thread", messages: [], updatedAt: 1 }],
      }))
    })
    await waitFor(() => expect(result.current.threads.some((thread) => thread.id === "server-thread")).toBe(true))
    await act(async () => {
      deliverChat(sse([JSON.stringify({ type: "text-delta", delta: "New answer" })]))
      await sending
    })
    expect(result.current.threads.some((thread) => thread.id === "server-thread")).toBe(true)
    const writes = vi.mocked(global.fetch).mock.calls.filter(([url, init]) => url === "/api/auth/history" && init?.method === "POST")
    expect(writes).toHaveLength(1)
    expect(JSON.parse(String(writes[0][1]?.body)).threads.map((thread: { id: string }) => thread.id)).toContain("server-thread")
  })

  it.each(["partial-error", "personal"])("excludes %s exchanges from the next request", async (kind) => {
    mockGuestSession()
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(sse([
        JSON.stringify({ type: "text-delta", delta: "Excluded reply" }),
        JSON.stringify(kind === "personal" ? { type: "personal-data-flag" } : { type: "error", code: "FAILED" }),
      ]))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "Valid reply" })]))
    const { result } = renderHook(() => useAuraChat())
    await act(async () => { await result.current.handleSendMessage("Excluded question") })
    await act(async () => { await result.current.handleSendMessage("Next question") })
    const [, init] = vi.mocked(global.fetch).mock.calls[1]
    expect(JSON.parse(init!.body as string).history).toEqual([])
  })

  it("retains a successful regeneration after a request failed without a reply", async () => {
    mockGuestSession()
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "error", code: "FAILED" })]))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "Recovered answer" })]))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "Follow-up answer" })]))
    const { result } = renderHook(() => useAuraChat())
    await act(async () => { await result.current.handleSendMessage("Original question") })
    expect(result.current.messages[0].is_error).toBe(true)
    await act(async () => { await result.current.handleSendMessage("Original question", { regenerate: true }) })
    await act(async () => { await result.current.handleSendMessage("Explain that") })
    const [, init] = vi.mocked(global.fetch).mock.calls[2]
    expect(JSON.parse(init!.body as string).history).toEqual([
      { role: "user", content: "Original question" },
      { role: "assistant", content: "Recovered answer" },
    ])
  })

  it("does not authorize a cancelled calendar change on a later ok", async () => {
    mockGuestSession()
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(sse([{ type: "calendar-action", action: {
        type: "confirmation_required", provider: "google_calendar", action: "unsync_timetable",
      } }]))
      .mockResolvedValueOnce(sse([{ type: "text-delta", delta: "No action" }]))
    const { result } = renderHook(useAuraChat)
    await act(async () => { await result.current.handleSendMessage("Remove my classes") })
    expect(result.current.messages.at(-1)?.calendar_action).toBeDefined()
    act(() => result.current.cancelCalendarAction())
    expect(result.current.messages.at(-1)?.calendar_action).toBeUndefined()
    await act(async () => { await result.current.handleSendMessage("ok") })
    const sent = JSON.parse(vi.mocked(global.fetch).mock.calls[1][1]!.body as string)
    expect(JSON.stringify(sent.history)).not.toContain("Confirm to remove")
  })

  it("keeps unclassified partial text out of browser storage when stopped", async () => {
    mockGuestSession()
    let finish!: () => void
    const body = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('data: {"type":"text-delta","delta":"private score"}\n\n'))
        finish = () => controller.close()
      },
    })
    vi.mocked(global.fetch).mockResolvedValueOnce(new Response(body, { headers: { "Content-Type": "text/event-stream" } }))
    const { result } = renderHook(useAuraChat)
    let pending!: Promise<void>
    act(() => { pending = result.current.handleSendMessage("My result") })
    await waitFor(() => expect(result.current.messages.at(-1)?.content).toBe("private score"))
    act(() => result.current.stopGeneration())
    finish()
    await pending
    expect(result.current.messages.at(-1)?.is_personal_data).toBe(true)
    expect(JSON.stringify(localStorage)).not.toContain("private score")
  })

  it.each(["sync_timetable", "unsync_timetable", "legacy_sync"])("retains only safe pending %s confirmation context", async (action) => {
    mockGuestSession()
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(sse([
        JSON.stringify({ type: "text-delta", delta: "Private class details and student name" }),
        JSON.stringify({ type: "personal-data-flag" }),
        JSON.stringify({ type: "calendar-action", action: {
          type: action === "legacy_sync" ? "timetable_sync_confirmation" : "confirmation_required", provider: "google_calendar", action,
          message: "Private preview details",
        } }),
      ]))
      .mockResolvedValueOnce(sse([
        JSON.stringify({ type: "text-delta", delta: "Calendar action completed" }),
        JSON.stringify({ type: "personal-data-flag" }),
      ]))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "No pending action" })]))
    const { result } = renderHook(() => useAuraChat())
    await act(async () => { await result.current.handleSendMessage("Manage private calendar") })
    await act(async () => { await result.current.handleSendMessage("confirm") })
    const sent = JSON.parse(vi.mocked(global.fetch).mock.calls[1][1]!.body as string)
    expect(sent.history).toHaveLength(2)
    expect(sent.history[1]).toEqual({ role: "assistant", content: action === "unsync_timetable"
      ? "Confirm to remove AURA timetable events from Google Calendar."
      : "Confirm to sync your timetable to Google Calendar." })
    expect(JSON.stringify(sent.history)).not.toMatch(/private/i)
    await act(async () => { await result.current.handleSendMessage("confirm") })
    const later = JSON.parse(vi.mocked(global.fetch).mock.calls[2][1]!.body as string)
    expect(later.history).toEqual([])
  })

  it("retains the user's timetable edit request without the private preview or a calendar sync", async () => {
    mockGuestSession()
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(sse([
        JSON.stringify({ type: "text-delta", delta: "Private cohort and current timetable details" }),
        JSON.stringify({ type: "personal-data-flag" }),
        JSON.stringify({ type: "calendar-action", action: {
          type: "confirmation_required", provider: "aura_timetable", action: "edit_timetable",
        } }),
      ]))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "Applied" })]))
    const { result } = renderHook(() => useAuraChat())
    await act(async () => { await result.current.handleSendMessage("Move IT302 to Monday at 5pm") })
    await act(async () => { await result.current.handleSendMessage("confirm") })
    const sent = JSON.parse(vi.mocked(global.fetch).mock.calls[1][1]!.body as string)
    expect(sent.history).toEqual([
      { role: "user", content: "Move IT302 to Monday at 5pm" },
      { role: "assistant", content: "Confirm to apply the requested timetable change." },
    ])
    expect(JSON.stringify(sent.history)).not.toMatch(/private|Google Calendar/i)
  })

  it("explains a broken connection without silently repeating a write", async () => {
    mockGuestSession()
    vi.mocked(global.fetch).mockRejectedValueOnce(new TypeError("network error"))
    const { result } = renderHook(useAuraChat)
    await act(async () => { await result.current.handleSendMessage("Confirm my booking") })
    expect(result.current.errorMessage).toMatch(/connection was interrupted/)
    expect(result.current.messages.at(-1)).toMatchObject({ role: "user", is_error: true })
    expect(vi.mocked(global.fetch).mock.calls.filter(([url]) => url === "/api/chat")).toHaveLength(1)
  })

  it("does not reuse a stream that ended before its completion marker", async () => {
    mockGuestSession()
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(new Response('data: {"type":"text-delta","delta":"partial"}\n\n', {
        headers: { "Content-Type": "text/event-stream" },
      }))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "Valid answer" })]))
    const { result } = renderHook(() => useAuraChat())
    await act(async () => { await result.current.handleSendMessage("Interrupted question") })
    expect(result.current.messages.at(-1)).toMatchObject({
      role: "assistant", content: "partial", is_error: true, is_personal_data: true,
    })
    expect(JSON.stringify(localStorage)).not.toContain("partial")
    await act(async () => { await result.current.handleSendMessage("Next question") })
    const [, init] = vi.mocked(global.fetch).mock.calls[1]
    expect(JSON.parse(init!.body as string).history).toEqual([])
  })

  it("keeps compaction progress when the current answer fails", async () => {
    mockGuestSession()
    const messages = Array.from({ length: 18 }, (_, i) => ({
      role: i % 2 ? "assistant" : "user", content: `turn ${i}`,
    }))
    localStorage.setItem(chatStorageKeys("anonymous").threads, JSON.stringify([
      { id: "long-chat", title: "Long chat", messages, updatedAt: 1 },
    ]))
    localStorage.setItem(chatStorageKeys("anonymous").active, "long-chat")
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(sse([
        JSON.stringify({ type: "summary-update", summary: "Earlier topics", foldedTurns: 12 }),
        JSON.stringify({ type: "error", code: "FAILED" }),
      ]))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "Valid answer" })]))
    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    await act(async () => { await result.current.handleSendMessage("Failed question") })
    await act(async () => { await result.current.handleSendMessage("Next question") })
    const [, init] = vi.mocked(global.fetch).mock.calls[1]
    const request = JSON.parse(init!.body as string)
    expect(request.summary).toBe("Earlier topics")
    expect(request.history).toEqual(messages.slice(12))
  })
})
