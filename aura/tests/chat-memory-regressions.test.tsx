import { act, renderHook, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"
import { useAuraChat } from "../hooks/use-aura-chat"
import { chatStorageKeys } from "../lib/auth/chat-storage"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

function mockGuestSession(): void {
  vi.mocked(useSession).mockReturnValue({
    data: null, status: "unauthenticated", update: vi.fn(),
  })
}

function sse(events: string[]): Response {
  return new Response(`${events.map((event) => `data: ${event}\n\n`).join("")}data: [DONE]\n\n`, {
    status: 200, headers: { "Content-Type": "text/event-stream" },
  })
}

describe("chat memory regressions", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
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

  it("does not reuse a stream that ended before its completion marker", async () => {
    mockGuestSession()
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(new Response('data: {"type":"text-delta","delta":"partial"}\n\n', {
        headers: { "Content-Type": "text/event-stream" },
      }))
      .mockResolvedValueOnce(sse([JSON.stringify({ type: "text-delta", delta: "Valid answer" })]))
    const { result } = renderHook(() => useAuraChat())
    await act(async () => { await result.current.handleSendMessage("Interrupted question") })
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
