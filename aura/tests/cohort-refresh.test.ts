import { act, renderHook } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import { useCohortProfile } from "@/hooks/use-cohort-profile"
import { jsonResponse } from "./helpers/test-utils"

it("keeps the refreshed cohort when the original read finishes last", async () => {
  let finish!: (response: Response) => void
  const initial = new Promise<Response>(resolve => { finish = resolve })
  const fetch = vi.fn()
    .mockReturnValueOnce(initial)
    .mockResolvedValueOnce(jsonResponse({ options: [] }))
    .mockResolvedValueOnce(jsonResponse({ saved: true }))
    .mockResolvedValueOnce(jsonResponse({ current_sec: "B" }))
  vi.stubGlobal("fetch", fetch)
  try {
    const { result } = renderHook(useCohortProfile)
    await act(async () => {
      await result.current.saveCohort({ program: "BTech", year: 1, semester: 2, section: "B" })
    })
    await act(async () => { finish(jsonResponse({ current_sec: "A" })) })
    expect(result.current.profile?.current_sec).toBe("B")
  } finally {
    vi.unstubAllGlobals()
  }
})
