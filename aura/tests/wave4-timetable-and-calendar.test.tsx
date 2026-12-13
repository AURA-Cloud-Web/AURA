import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { TimetableSetupCard } from "@/components/features/dashboard/TimetableSetupCard"
import { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { clearDocumentCache, getCachedDocument, prefetchDocumentContent, setCachedDocument } from "@/lib/document-cache"

function json(data: unknown, status = 200) {
  return Response.json(data, { status })
}

afterEach(() => {
  clearDocumentCache()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe("Wave 4 timetable and calendar regressions", () => {
  it("loads electives only after saving a winter postgraduate cohort and keeps selected courses", async () => {
    const complete = vi.fn()
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/profile/cohort-options") {
        return json({ options: [{
          program: "MTech", branches: ["ICT", "VLSI"],
          years: [{ year: 1, semesters: [2], sections: [] }],
        }] })
      }
      if (url === "/api/profile/cohort") {
        return json({ is_configured: init?.method === "POST" })
      }
      if (url === "/api/timetable/electives" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ course_codes: ["EL301"] })
        return json({ status: "saved" })
      }
      if (url === "/api/timetable/electives") {
        return json({ electives: [{ course_code: "EL301", course_name: "Embedded Systems", selected: true }] })
      }
      throw new Error(`Unexpected request ${url}`)
    })
    vi.stubGlobal("fetch", fetch)
    render(<TimetableSetupCard onComplete={complete} />)
    fireEvent.change(await screen.findByLabelText("Branch"), { target: { value: "VLSI" } })
    fireEvent.click(screen.getByRole("button", { name: "Year 1" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Common" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(fetch.mock.calls.some(([url]) => url === "/api/timetable/electives")).toBe(false)
    fireEvent.click(screen.getByRole("button", { name: "I don't have a lab group" }))
    expect(await screen.findByRole("button", { name: /Embedded Systems/ })).toHaveAttribute("aria-pressed", "true")
    const saveCohort = fetch.mock.calls.find(([url, init]) => url === "/api/profile/cohort" && init?.method === "POST")
    expect(JSON.parse(String(saveCohort?.[1]?.body))).toEqual({
      program: "MTech", branch: "VLSI", year: 1, semester: 2, section: "ALL", lab_group: null,
    })
    fireEvent.click(screen.getByRole("button", { name: "Save & Show My Timetable" }))
    await waitFor(() => expect(complete).toHaveBeenCalledOnce())
  })

  it("polls the queued job until completion and stays connected after a failed disconnect", async () => {
    vi.useFakeTimers()
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/calendar/status") return json({ linked: true })
      if (url === "/api/calendar/disconnect") return json({ detail: "Could not unlink" }, 502)
      if (url === "/api/calendar/timetable/sync" && init?.method === "POST") {
        return json({ status: "queued", job_id: "queued/one" }, 202)
      }
      if (url === "/api/calendar/timetable/sync?job_id=queued%2Fone") {
        const polls = fetch.mock.calls.filter(([path]) => path === url)
        return polls.length === 1 ? json({ state: "syncing" }) : json({ state: "completed", created: 4 })
      }
      throw new Error(`Unexpected request ${url}`)
    })
    vi.stubGlobal("fetch", fetch)
    const { result } = renderHook(() => useGoogleCalendarSync())
    await act(async () => {})
    expect(result.current.status).toBe("connected")

    let sync: Promise<void>
    await act(async () => { sync = result.current.sync() })
    expect(result.current.status).toBe("syncing")
    expect(result.current.lastSync).toBeNull()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
      await sync
    })
    expect(result.current.lastSync?.created).toBe(4)
    await act(() => result.current.disconnect())
    expect(result.current.status).toBe("connected")
    expect(result.current.error).toBe("Could not unlink")
  })

  it("bounds the document cache and discards a response from the previous account", async () => {
    for (let index = 0; index < 40; index++) setCachedDocument(`doc-${index}`, "cached")
    expect(getCachedDocument("doc-0")).toBeUndefined()
    expect(getCachedDocument("doc-39")).toBe("cached")

    let resolveResponse: (response: Response) => void = () => {}
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { resolveResponse = resolve })))
    const request = prefetchDocumentContent("previous-account")
    clearDocumentCache()
    resolveResponse(json({ content: "private document" }))
    await expect(request).rejects.toMatchObject({ name: "AbortError" })
    expect(getCachedDocument("previous-account")).toBeUndefined()
    expect(getCachedDocument("doc-39")).toBeUndefined()
  })
})
