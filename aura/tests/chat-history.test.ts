import { describe, expect, it } from "vitest"
import { foldedSourceCount, prepareBackendHistory } from "../lib/chat-history"
import type { ChatMessage } from "../lib/chat-types"

describe("safe conversation history", () => {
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
