import { act, renderHook, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { useLlmKeys } from "@/hooks/use-llm-keys"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import { useSharedEvents } from "@/hooks/use-shared-events"

afterEach(() => vi.unstubAllGlobals())

/** Answers reads at once and holds each write until the test releases it. */
function holdWrites(read: () => unknown) {
  let release: (response: Response) => void = () => {}
  vi.stubGlobal("fetch", vi.fn((_url: string, init?: RequestInit) => {
    if (!init?.method || init.method === "GET") return Promise.resolve(Response.json(read()))
    return new Promise<Response>((resolve) => { release = resolve })
  }))
  return (response: Response) => release(response)
}

const refused = () => Response.json({ error: "Not saved" }, { status: 500 })

describe("changes show before the server answers", () => {
  it("puts an RSVP back when it is not saved", async () => {
    const release = holdWrites(() => ({ events: [{ event_id: "e1", my_rsvp: "interested" }, { event_id: "e2" }] }))
    const { result, unmount } = renderHook(() => useSharedEvents())
    await waitFor(() => expect(result.current.events).toHaveLength(2))
    let saving: Promise<boolean>
    act(() => { saving = result.current.rsvpEvent("e1", "going") })
    expect(result.current.events[0].my_rsvp).toBe("going")
    expect(result.current.events[1].my_rsvp).toBeUndefined()
    await act(async () => { release(refused()); await saving })
    expect(result.current.events[0].my_rsvp).toBe("interested")
    unmount()
  })

  it("pauses a goal at once, and leaves planner actions to the server", async () => {
    const release = holdWrites(() => ({ goals: [{ goal_id: "g1", status: "ACTIVE" }] }))
    const { result, unmount } = renderHook(() => useSchedulingGoals({ streamEvents: false }))
    await waitFor(() => expect(result.current.goals).toHaveLength(1))
    for (const [action, shown] of [["pause", "PAUSED"], ["replan", "ACTIVE"]] as const) {
      let saving: Promise<boolean>
      act(() => { saving = result.current.runGoalAction("g1", action) })
      expect(result.current.goals[0].status).toBe(shown)
      await act(async () => { release(refused()); await saving })
      expect(result.current.goals[0].status).toBe("ACTIVE")
    }
    unmount()
  })

  it("switches and removes API keys at once, one main key per provider", async () => {
    const entry = (id: string, provider: string, isPrimary: boolean) => ({ id, provider, isPrimary, isActive: true, dailyTokenLimit: 5 })
    const entries = [entry("a", "groq", true), entry("b", "groq", false), entry("c", "gemini", true)]
    const release = holdWrites(() => ({ keys: [], entries }))
    const { result } = renderHook(() => useLlmKeys(true))
    await waitFor(() => expect(result.current.data?.entries).toHaveLength(3))
    let saving: Promise<{ ok: boolean }>
    act(() => { saving = result.current.updateKeyEntry("groq", "b", { isPrimary: true, clearDailyLimit: true }) })
    expect(result.current.data?.entries?.map((e) => e.isPrimary)).toEqual([false, true, true])
    expect(result.current.data?.entries?.[1].dailyTokenLimit).toBeNull()
    await act(async () => { release(refused()); await saving })
    expect(result.current.data?.entries).toEqual(entries)

    act(() => { saving = result.current.removeKeyEntry("groq", "a") })
    expect(result.current.data?.entries?.map((e) => e.id)).toEqual(["b", "c"])
    await act(async () => { release(Response.json({ keys: [], entries: entries.slice(1) })); await saving })
    expect(result.current.data?.entries?.map((e) => e.id)).toEqual(["b", "c"])
  })
})
