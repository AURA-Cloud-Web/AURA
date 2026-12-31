import { describe, expect, it } from "vitest"
import { foldedSourceCount, prepareBackendHistory, prepareHistorySnapshot } from "../lib/chat-history"
import { computeHistoryTailStart } from "../hooks/use-aura-chat"
import type { ChatMessage } from "../lib/chat-types"

describe("safe conversation history", () => {
  it("syncs long and short threads together and preserves the summary boundary after reload", () => {
    const messages: ChatMessage[] = Array.from({ length: 101 }, (_, i) => ({
      role: i % 2 ? "assistant" : "user", content: String(i),
    }))
    const long = { id: "one", title: "Long", messages, summary: "Earlier turns", summaryTurnCount: 90 }
    const short = { id: "two", title: "Short", messages: messages.slice(-2) }
    const [saved, other] = prepareHistorySnapshot([long, short])
    expect(saved.messages).toHaveLength(100)
    expect(saved.messages.slice(saved.summaryTurnCount)).toEqual(messages.slice(90))
    expect(other).toEqual(short)
    expect(long.messages).toHaveLength(101)
    expect(prepareHistorySnapshot([{ ...long, summaryTurnCount: 0 }])[0].summaryTurnCount).toBe(0)
  })
  it.each([
    { content: "partial answer", is_error: true },
    { content: "private grades", is_personal_data: true },
    { content: "[Personal data — not stored]" },
    { content: "Sorry, I encountered an error while generating a response." },
  ])("omits the whole unsafe exchange: %j", (bad) => {
    const messages: ChatMessage[] = [
      { role: "user", content: "excluded question" },
      { role: "assistant", ...bad },
      { role: "user", content: "valid follow-up" },
      { role: "assistant", content: "valid answer" },
    ]
    const prepared = prepareBackendHistory(messages)
    expect(prepared.history).toEqual(messages.slice(2))
    expect(prepared.sourceIndices).toEqual([2, 3])
    expect(foldedSourceCount(prepared.sourceIndices, 2)).toBe(4)
    expect(foldedSourceCount(prepared.sourceIndices, 0)).toBe(0)
  })

  it("excludes a failed request with no assistant reply", () => {
    const prepared = prepareBackendHistory([
      { role: "user", content: "network failure", is_error: true },
      { role: "user", content: "next question" },
    ])
    expect(prepared.history).toEqual([{ role: "user", content: "next question" }])
    expect(foldedSourceCount(prepared.sourceIndices, 1)).toBe(2)
  })

  it("does not restore a failed, unrelated, or persisted private confirmation", () => {
    const messages: ChatMessage[] = [
      { role: "user", content: "Remove my calendar events" },
      { role: "assistant", content: "Private preview", is_personal_data: true,
        calendar_action: { type: "confirmation_required", provider: "google_calendar", action: "unsync_timetable" } },
    ]
    expect(prepareBackendHistory(messages, "What are the fees?").history).toEqual([])
    expect(prepareBackendHistory(messages, "cancel").history).toEqual([])
    expect(prepareBackendHistory([messages[0], { ...messages[1], is_error: true }], "confirm").history).toEqual([])
    expect(prepareBackendHistory([messages[0], { role: "assistant", content: "[Personal data — not stored]", is_personal_data: true }], "confirm").history).toEqual([])
  })

  it("carries sanitized control context for anaphoric calendar removal after live sync without leaking event details", () => {
    const synced: ChatMessage[] = [
      { role: "user", content: "can you add my timetable into calender" },
      { role: "assistant", content: "Done — your timetable is synced to Google Calendar (18 created, 0 updated, 0 removed).", is_personal_data: true },
    ]
    const prepared = prepareBackendHistory(synced, "remove it")
    expect(prepared.history).toEqual([
      { role: "user", content: "Manage my Google Calendar timetable." },
      { role: "assistant", content: "Done — your timetable is synced to Google Calendar." },
    ])
    expect(prepareBackendHistory(synced, "What are the hostel fees?").history).toEqual([])
    expect(prepareBackendHistory([synced[0], { role: "assistant", content: "[Personal data — not stored]", is_personal_data: true }], "remove it").history).toEqual([])
  })

  it("keeps valid context and maps repeated compactions over excluded exchanges", () => {
    const messages: ChatMessage[] = Array.from({ length: 18 }, (_, i) => ({
      role: i % 2 ? "assistant" : "user", content: `turn ${i}`,
      is_error: i === 3 || undefined,
    }))
    const first = prepareBackendHistory(messages)
    const pointer = foldedSourceCount(first.sourceIndices, 10)
    expect(pointer).toBe(12)
    const second = prepareBackendHistory(messages.slice(pointer))
    expect(second.history.map((turn) => turn.content)).toEqual(messages.slice(12).map((turn) => turn.content))
  })
})

describe("computeHistoryTailStart (MEM-03)", () => {
  it.each([
    ["never skips past priorSummaryCount when window is full", 10, 40, 10],
    ["starts at priorSummaryCount when unsummarised span fits", 4, 12, 4],
    ["sends full transcript when nothing has been summarised", 0, 30, 0],
    ["clamps a summary pointer that overshoots transcript", 99, 5, 5],
    ["handles an empty transcript", 0, 0, 0],
  ])("%s (%i, %i -> %i)", (_label, priorSummaryCount, totalMessages, expected) => {
    expect(computeHistoryTailStart(priorSummaryCount, totalMessages)).toBe(expected)
  })
})

it("bounds oversized replies in the sync copy only", () => {
  const message = { role: "assistant" as const, content: "x".repeat(21000) }
  const [copy] = prepareHistorySnapshot([{ id: "chat", title: "Chat", messages: [message] }])
  expect(copy.messages[0].content.length).toBeLessThanOrEqual(20000)
  expect(message.content).toHaveLength(21000)
})
