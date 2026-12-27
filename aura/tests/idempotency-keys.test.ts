import { describe, expect, it, vi } from "vitest"
import { act, renderHook } from "@testing-library/react"
import { forwardIdempotencyKey, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"

describe("idempotency keys", () => {
  it("keeps the key across retries and drops it after an answer", () => {
    const first = idempotencyKey("goal", { title: "Revise" })
    expect(idempotencyKey("goal", { title: "Revise" })).toBe(first)
    expect(idempotencyKey("goal", { title: "Revise DSA" })).not.toBe(first)
    expect(idempotencyKey("event", { title: "Revise" })).not.toBe(first)
    settleIdempotencyKey(first)
    expect(idempotencyKey("goal", { title: "Revise" })).not.toBe(first)
  })

  it("forwards only a key the browser sent", () => {
    expect(forwardIdempotencyKey(new Request("http://x/"))).toEqual({})
    expect(forwardIdempotencyKey(new Request("http://x/", { headers: { "Idempotency-Key": "abc-12345" } })))
      .toEqual({ "Idempotency-Key": "abc-12345" })
  })

  it("repeats a goal with the same key after the connection drops", async () => {
    const keys: (string | null)[] = []
    let answers = 0
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method !== "POST") return new Response(JSON.stringify({ goals: [] }))
      keys.push(new Headers(init.headers).get("Idempotency-Key"))
      answers += 1
      if (answers === 1) throw new TypeError("network lost")
      return new Response("{}", { status: 201 })
    }))
    const { result, unmount } = renderHook(() => useSchedulingGoals({ streamEvents: false }))
    const goal = { title: "Finish lab 3", target_minutes: 60 }
    for (const expected of [false, true, true]) {
      await act(async () => {
        expect(await result.current.createGoal(goal)).toBe(expected)
      })
    }
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    expect(keys[2]).not.toBe(keys[0])
    unmount()
    vi.unstubAllGlobals()
  })
})
