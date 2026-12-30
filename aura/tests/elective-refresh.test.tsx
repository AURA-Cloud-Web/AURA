import { act, renderHook } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import { useElectives } from "@/hooks/use-electives"
import { jsonResponse } from "./helpers/test-utils"

it("ignores an older response even if the transport delivers it after cancellation", async () => {
  const requests: { signal: AbortSignal, finish: (response: Response) => void }[] = []
  const fetchMock = vi.spyOn(global, "fetch").mockImplementation((_, init) =>
    new Promise<Response>((finish) => requests.push({ signal: init!.signal!, finish })))
  try {
    const { result, unmount } = renderHook(() => useElectives())
    act(() => { void result.current.refetch() })
    expect(requests[0].signal.aborted).toBe(true)
    await act(async () => { requests[1].finish(jsonResponse({ electives: [{ course_code: "NEW" }] })) })
    await act(async () => { requests[0].finish(jsonResponse({ electives: [{ course_code: "OLD" }] })) })
    expect(result.current.data?.electives[0].course_code).toBe("NEW")
    act(() => { void result.current.refetch() })
    unmount()
    expect(requests[2].signal.aborted).toBe(true)
  } finally {
    fetchMock.mockRestore()
  }
})
