import { act, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}))

import CalendarSettingsPage from "@/app/settings/calendar/page"
import SettingsHubPage from "@/app/settings/page"
import { CalendarConfirmationCard } from "@/components/features/chat-ui/CalendarConfirmationCard"
import { toCalendarSyncAction } from "@/components/features/chat-ui/calendar-sync-presentation"
import { TimetableSyncCard } from "@/components/features/chat-ui/TimetableSyncCard"
import { TimetableCard } from "@/components/features/dashboard/TimetableCard"
import { TimetableSetupCard } from "@/components/features/dashboard/TimetableSetupCard"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { jsonResponse, mockSessionValue, sseResponse, stubDomEnvironment } from "./helpers/test-utils"

describe("Calendar sync, OAuth guard, and timetable UI", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    global.fetch = vi.fn()
    stubDomEnvironment()
  })

  afterEach(() => {
    window.history.replaceState(null, "", "/")
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it.each([
    [
      "preview response -> confirmation action",
      "This will create or update 10 recurring weekly events on your Google Calendar — one per class — with popup reminders, running until the end of the semester. Confirm to proceed.",
      { type: "timetable_sync_confirmation", status: "pending", event_count: 10 },
    ],
    [
      "queued backend response -> sync action",
      "Sync started in the background for 10 slots. Check status at GET /calendar/timetable/sync/status.",
      { type: "timetable_sync", status: "pending", event_count: 10 },
    ],
    ["normal assistant response -> undefined", "Your timetable is ready to view.", undefined],
  ])("toCalendarSyncAction converts %s", (_label, text, expected) => {
    expect(toCalendarSyncAction(text)).toEqual(expected)
  })

  it("labels a timetable edit without offering a Google Calendar sync", () => {
    render(
      <CalendarConfirmationCard
        action={{ type: "confirmation_required", provider: "aura_timetable", action: "edit_timetable" }}
        onConfirm={vi.fn()}
      />,
    )
    expect(screen.getByText("Change your timetable?")).toBeInTheDocument()
    expect(screen.queryByText(/Google Calendar/)).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Confirm" })).toBeEnabled()
  })

  it("saves independent lab and tutorial choices from the selected cohort", async () => {
    const complete = vi.fn()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === "/api/profile/cohort-options") {
        return jsonResponse({ options: [{ program: "BTech", branches: ["ICT"], years: [
          { year: 1, semesters: [2], sections: [], groups: { "": ["G2", "T3"], EVD: ["G6"] } },
        ] }] })
      }
      return jsonResponse({ is_configured: init?.method === "POST" })
    })
    vi.stubGlobal("fetch", fetchMock)
    render(<TimetableSetupCard onComplete={complete} />)
    fireEvent.click(await screen.findByRole("button", { name: "Year 1" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Common" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.queryByRole("button", { name: "G6" })).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "G2" }))
    fireEvent.change(screen.getByLabelText("Tutorial group"), { target: { value: "T3" } })
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    await waitFor(() => expect(complete).toHaveBeenCalledOnce())
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST")
    expect(JSON.parse(String(post?.[1]?.body)).lab_group).toBe("G2/T3")
  })

  it("loads electives only after saving a winter postgraduate cohort and keeps selected courses", async () => {
    const complete = vi.fn()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === "/api/profile/cohort-options") {
        return jsonResponse({
          options: [{ program: "MTech", branches: ["ICT", "VLSI"], years: [{ year: 1, semesters: [2], sections: [] }] }],
        })
      }
      if (url === "/api/profile/cohort") return jsonResponse({ is_configured: init?.method === "POST" })
      if (url === "/api/timetable/electives" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ course_codes: ["EL301"] })
        return jsonResponse({ status: "saved" })
      }
      if (url === "/api/timetable/electives") {
        return jsonResponse({ electives: [{ course_code: "EL301", course_name: "Embedded Systems", selected: true }] })
      }
      throw new Error(`Unexpected request ${url}`)
    })
    vi.stubGlobal("fetch", fetchMock)

    render(<TimetableSetupCard onComplete={complete} />)
    fireEvent.change(await screen.findByLabelText("Branch"), { target: { value: "VLSI" } })
    fireEvent.click(screen.getByRole("button", { name: "Year 1" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Common" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(fetchMock.mock.calls.some(([url]) => url === "/api/timetable/electives")).toBe(false)
    fireEvent.click(screen.getByRole("button", { name: "I don't have a lab group" }))
    expect(await screen.findByRole("button", { name: /Embedded Systems/ })).toHaveAttribute("aria-pressed", "true")
    const saveCohort = fetchMock.mock.calls.find(([url, init]) => url === "/api/profile/cohort" && init?.method === "POST")
    expect(JSON.parse(String(saveCohort?.[1]?.body))).toEqual({
      program: "MTech", branch: "VLSI", year: 1, semester: 2, section: "ALL", lab_group: null,
    })
    fireEvent.click(screen.getByRole("button", { name: "Save and show my timetable" }))
    await waitFor(() => expect(complete).toHaveBeenCalledOnce())
  })

  describe("with a saved timetable", () => {
    const electives = [
      { course_code: "IT559", course_name: "Distributed Systems", selected: true },
      { course_code: "EL301", course_name: "Embedded Systems", selected: false },
      { course_code: "HM 402", course_name: "Film Studies", selected: false },
    ]
    const posts: { url: string; body: unknown }[] = []
    beforeEach(() => {
      posts.length = 0
      vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (init?.method === "POST") {
          posts.push({ url, body: JSON.parse(String(init.body)) })
          return jsonResponse({ status: "saved" })
        }
        if (url === "/api/timetable/electives") return jsonResponse({ electives })
        if (url === "/api/profile/cohort") {
          return jsonResponse({
            current_year: 3, current_sem: 6, current_sec: "B", current_lab_group: "G2/T3", cohort_key: "ICTCS", is_configured: true,
          })
        }
        const years = [2, 3].map((year) => ({
          year, semesters: [5, 6], sections: ["A", "B"], elective_branches: [""], groups: { "": ["G1", "G2", "T3"] },
        }))
        return jsonResponse({ options: [
          { program: "MTech", branches: ["ICT"], branch_keys: { ICT: "MTECHICT" }, years },
          { program: "BTech", branches: ["ICT", "ICT-CS"], branch_keys: { ICT: "ICT", "ICT-CS": "ICTCS" }, years },
        ] })
      }))
    })
    const next = () => fireEvent.click(screen.getByRole("button", { name: "Next" }))

    it("starts from the choices saved last time", async () => {
      render(<TimetableSetupCard onComplete={vi.fn()} />)
      expect(await screen.findByLabelText("Branch")).toHaveValue("ICT-CS")
      expect(screen.getByRole("button", { name: "Year 3" })).toHaveAttribute("aria-pressed", "true")
      expect(screen.getByLabelText("Semester")).toHaveValue("6")
      next()
      expect(screen.getByRole("button", { name: "B" })).toHaveAttribute("aria-pressed", "true")
      next()
      expect(screen.getByRole("button", { name: "G2" })).toHaveAttribute("aria-pressed", "true")
      expect(screen.getByLabelText("Tutorial group")).toHaveValue("T3")
      next()
      await screen.findByLabelText("Search electives")
      expect(posts).toEqual([{ url: "/api/profile/cohort", body: {
        program: "BTech", branch: "ICT-CS", year: 3, semester: 6, section: "B", lab_group: "G2/T3",
      } }])
    })

    it("does not carry an old group into another section", async () => {
      render(<TimetableSetupCard onComplete={vi.fn()} />)
      await screen.findByLabelText("Branch")
      next()
      fireEvent.click(screen.getByRole("button", { name: "A" }))
      next()
      expect(screen.getByRole("button", { name: "G2" })).toHaveAttribute("aria-pressed", "false")
      expect(screen.getByLabelText("Tutorial group")).toHaveValue("")
      expect(screen.getByRole("button", { name: "Next" })).toBeDisabled()
    })

    it("finds electives by name or code and keeps the hidden ones selected", async () => {
      const complete = vi.fn()
      render(<TimetableSetupCard onComplete={complete} />)
      await screen.findByLabelText("Branch")
      next(); next(); next()
      const search = await screen.findByLabelText("Search electives")
      expect(screen.getByRole("status")).toHaveTextContent("Selected: IT559")
      fireEvent.change(search, { target: { value: "embed" } })
      expect(screen.queryByRole("button", { name: /Distributed Systems/ })).toBeNull()
      fireEvent.click(screen.getByRole("button", { name: /Embedded Systems/ }))
      fireEvent.change(search, { target: { value: "hm402" } })
      expect(screen.getByRole("button", { name: /Film Studies/ })).toBeInTheDocument()
      fireEvent.change(search, { target: { value: "zzz" } })
      expect(screen.getByRole("status")).toHaveTextContent("Selected: IT559, EL301. No elective matches “zzz”")
      fireEvent.click(screen.getByRole("button", { name: "Save and show my timetable" }))
      await waitFor(() => expect(complete).toHaveBeenCalledOnce())
      expect(posts.at(-1)).toEqual({ url: "/api/timetable/electives", body: { course_codes: ["IT559", "EL301"] } })
    })

    it("opens from the link in AURA's chat reply", async () => {
      window.history.replaceState(null, "", "/dashboard?setup=timetable")
      try {
        render(<TimetableCard />)
        expect(await screen.findByText("Set up your timetable")).toBeInTheDocument()
      } finally {
        window.history.replaceState(null, "", "/")
      }
    })
  })

  it("offers another try when the years and sections don't load", async () => {
    let up = false
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) !== "/api/profile/cohort-options") return jsonResponse({ is_configured: false })
      return up
        ? jsonResponse({ options: [{ program: "BTech", branches: ["ICT"], years: [{ year: 3, semesters: [5], sections: ["A"] }] }] })
        : jsonResponse({ detail: "down" }, 503)
    }))

    render(<TimetableSetupCard onComplete={vi.fn()} />)
    const retry = await screen.findByRole("button", { name: "Try again" })
    up = true
    fireEvent.click(retry)
    expect(await screen.findByRole("button", { name: "Year 3" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument()
  })

  it("polls the queued job until completion and stays connected after a failed disconnect", async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === "/api/calendar/status") return jsonResponse({ linked: true })
      if (url === "/api/calendar/disconnect") return jsonResponse({ detail: "Could not unlink" }, 502)
      if (url === "/api/calendar/timetable/sync" && init?.method === "POST") return jsonResponse({ status: "queued", job_id: "queued/one" }, 202)
      if (url === "/api/calendar/timetable/sync?job_id=queued%2Fone") {
        const polls = fetchMock.mock.calls.filter(([path]) => path === url)
        return polls.length === 1 ? jsonResponse({ state: "syncing" }) : jsonResponse({ state: "completed", created: 4 })
      }
      throw new Error(`Unexpected request ${url}`)
    })
    vi.stubGlobal("fetch", fetchMock)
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

  it("tracks queued -> running -> failed phases in useGoogleCalendarSync", async () => {
    let pollStep = 0
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/calendar/status") return jsonResponse({ linked: true, can_sync_timetable: true })
      if (url === "/api/calendar/timetable/sync") return jsonResponse({ status: "queued", job_id: "job-phase-test" }, 202)
      if (url.startsWith("/api/calendar/timetable/sync?job_id=")) {
        pollStep += 1
        return pollStep === 1
          ? jsonResponse({ state: "syncing", phase: "queued" })
          : jsonResponse({ state: "failed", hasWarnings: true })
      }
      return jsonResponse({}, 404)
    })

    const { result } = renderHook(() => useGoogleCalendarSync({ enabled: true }))
    await waitFor(() => expect(result.current.status).toBe("connected"))

    await act(async () => {
      await result.current.sync()
    })

    expect(result.current.status).toBe("connected")
    expect(result.current.syncPhase).toBe("failed")
    expect(result.current.error).toMatch(/could not sync your timetable/i)
  })

  it("skips automatic timetable sync after OAuth return when connect reason is calendar_plan", async () => {
    vi.resetModules()
    const { useGoogleCalendarSync: useSync } = await import("@/hooks/use-google-calendar-sync")
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/calendar/status") return jsonResponse({ linked: true, can_sync_timetable: true })
      if (url.startsWith("/api/calendar/connect")) return jsonResponse({ url: "#oauth" })
      if (url === "/api/calendar/timetable/sync") return jsonResponse({ status: "queued", job_id: "j1" }, 202)
      if (url.startsWith("/api/calendar/timetable/sync?job_id=")) {
        return jsonResponse({ state: "completed", created: 2, updated: 0, removed: 0, hasWarnings: false })
      }
      return jsonResponse({}, 404)
    })

    const { result } = renderHook(() => useSync({ enabled: true }))
    await waitFor(() => expect(result.current.status).toBe("connected"))
    await act(async () => { await result.current.connect({ returnTo: "/", reason: "calendar_plan" }) })
    expect(sessionStorage.getItem("aura.calendar.pendingConnectReason")).toBe("calendar_plan")

    window.history.replaceState({}, "", "/?calendar=connected")
    vi.resetModules()
    const { useGoogleCalendarSync: useSyncAfterReturn } = await import("@/hooks/use-google-calendar-sync")
    const { result: after } = renderHook(() => useSyncAfterReturn({ enabled: true }))
    await waitFor(() => expect(after.current.status).toBe("connected"))
    expect(sessionStorage.getItem("aura.calendar.pendingAutoSync")).toBeNull()
    expect(vi.mocked(global.fetch).mock.calls.some(([u]) => String(u).includes("/timetable/sync"))).toBe(false)

    // Omitted reason (Settings direct connect) still sets pendingAutoSync and runs sync on OAuth return
    vi.resetModules()
    const { useGoogleCalendarSync: useSettingsSync } = await import("@/hooks/use-google-calendar-sync")
    window.history.replaceState({}, "", "/settings/calendar?calendar=connected")
    const { result: settingsAfter } = renderHook(() => useSettingsSync({ enabled: true }))
    await waitFor(() => expect(settingsAfter.current.syncPhase).toBe("completed"))
    expect(vi.mocked(global.fetch).mock.calls.some(([u]) => String(u) === "/api/calendar/timetable/sync")).toBe(true)
  })

  it("explains a calendar link that did not finish, once", async () => {
    vi.resetModules()
    const { useGoogleCalendarSync: useSync } = await import("@/hooks/use-google-calendar-sync")
    vi.mocked(global.fetch).mockImplementation(async () => jsonResponse({ linked: false }))
    window.history.replaceState({}, "", "/settings/calendar?calendar=failed")
    const { result } = renderHook(() => useSync({ enabled: true }))
    await waitFor(() => expect(result.current.status).toBe("not_connected"))
    expect(result.current.error).toMatch(/was not connected/)
    expect(window.location.search).toBe("")
  })

  it("renders queued TimetableSyncCard + CalendarSettingsPage for students and unlocks calendar.events for faculty", async () => {
    mockSessionValue(useSession, "student")
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/calendar/status") return jsonResponse({ linked: true, can_sync_timetable: true })
      if (url === "/api/calendar/timetable/sync") {
        return jsonResponse({ state: "syncing", phase: "queued", created: 0, updated: 0, removed: 0, hasWarnings: false })
      }
      return jsonResponse({}, 404)
    })

    const { unmount: uSync } = render(<TimetableSyncCard eventCount={8} active={true} />)
    await waitFor(() => expect(screen.getByText(/Waiting to sync/)).toBeInTheDocument())
    uSync()

    const { unmount: uStuSettings } = render(<CalendarSettingsPage />)
    await waitFor(() => expect(screen.getByText("Connected")).toBeInTheDocument())
    expect(screen.getByRole("button", { name: /Sync timetable now/ })).toBeEnabled()
    uStuSettings()

    // Faculty: calendar.events & availability windows without student timetable sync
    mockSessionValue(useSession, "faculty", { email: "abhishek@dau.ac.in" })
    const calls: string[] = []
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      calls.push(`${init?.method ?? "GET"} ${url}`)
      if (url === "/api/calendar/status") return jsonResponse({ available: true, linked: true, scope: "calendar.events", can_write_calendar: true, can_sync_timetable: false })
      if (url === "/api/calendar/availability/rules") {
        return jsonResponse({ rules: [{ rule_id: "r-1", rule_type: "recurring_office_hours", day_of_week: 2, day: "Wednesday", start_time: "14:00", end_time: "16:00", slot_duration_minutes: 30, location: "Room 214" }] })
      }
      if (url === "/api/calendar/policies") return jsonResponse({ default_duration_minutes: 30, buffer_minutes: 10, min_notice_minutes: 60, max_horizon_days: 14, cancellation_deadline_minutes: 60, auto_confirm_office_hours: false, working_hours_start: "09:00", working_hours_end: "18:00" })
      return jsonResponse({ ok: true })
    })

    const { unmount: uHub } = render(<SettingsHubPage />)
    expect(screen.getByText("Calendar and office hours")).toBeInTheDocument()
    uHub()

    render(<CalendarSettingsPage />)
    await waitFor(() => expect(screen.getByText("Connected")).toBeInTheDocument())
    expect(screen.queryByRole("button", { name: /Sync timetable now/ })).toBeNull()
    expect(screen.getByText(/can add confirmed meetings to it/)).toBeInTheDocument()
    expect(screen.getByRole("radio", { name: /Add meetings too/ })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByText(/Wednesday, 14:00 to 16:00/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Add this time" }))
    await waitFor(() => expect(calls.some((c) => c.includes("PUT /api/calendar/availability/rules"))).toBe(true))
  })

  it("keeps loaded TimetableCard visible during background refreshes instead of flashing Loading", async () => {
    const jsDay = new Date(Date.now() + 5.5 * 60 * 60 * 1000).getUTCDay()
    const todayIdx = jsDay === 0 || jsDay === 6 ? 0 : jsDay - 1
    const todayName = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"][todayIdx]
    const mockSlot = {
      id: "s1", day_of_week: todayIdx, day: todayName,
      start_time: "09:30", end_time: "10:30",
      course_code: "IT301", course_name: "Operating Systems",
      session_type: "lecture", room: "CEP-101", is_custom: false,
    }
    let resolveSecondTimetable: ((res: Response) => void) | undefined
    let ttCall = 0
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/timetable/me") {
        ttCall += 1
        if (ttCall === 1) return jsonResponse({ cohort: { year: 2, sem: 4, sec: "A" }, lab_groups_available: ["G1", "G2"], timetable: [mockSlot] })
        return new Promise<Response>((resolve) => { resolveSecondTimetable = resolve })
      }
      if (url === "/api/calendar/status") return jsonResponse({ status: "connected" })
      return jsonResponse({})
    })

    render(<TimetableCard />)
    await waitFor(() => expect(screen.getAllByText(/Operating Systems/i).length).toBeGreaterThan(0))

    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000)
    act(() => { window.dispatchEvent(new Event("focus")) })
    vi.mocked(Date.now).mockRestore()
    await waitFor(() => expect(screen.getByText(/Updating/i)).toBeInTheDocument())
    expect(screen.getAllByText(/Operating Systems/i).length).toBeGreaterThan(0)
    expect(screen.queryByText(/Loading classes/i)).not.toBeInTheDocument()

    await act(async () => {
      resolveSecondTimetable?.(jsonResponse({ cohort: { year: 2, sem: 4, sec: "A" }, timetable: [mockSlot] }))
      await Promise.resolve()
      await Promise.resolve()
    })
  })

  it("shows core and elective classes together, with lectures, tutorials and labs apart", async () => {
    const slot = (id: string, day: number, start: string, end: string, session: string, type: string) => ({
      id, day_of_week: day, day: "", start_time: start, end_time: end, course_code: id, course_name: `Course ${id}`,
      session_type: session, course_type: type, room: null, is_custom: false,
    })
    vi.mocked(global.fetch).mockImplementation(async (input) => String(input) === "/api/timetable/me"
      ? jsonResponse({ cohort: { year: 4, sem: 8, sec: "A" }, timetable: [
          slot("LAB1", 1, "14:00", "16:00", "lab", "Core"),
          slot("TUT1", 1, "14:00", "15:00", "tutorial", "Technical Elective"),
          slot("CORE1", 4, "08:00", "08:50", "lecture", "Core"),
          slot("ELEC1", 1, "08:00", "08:50", "lecture", "Technical Elective"),
          slot("ELEC2", 4, "08:00", "09:20", "lecture", "Open Elective"),
        ] })
      : jsonResponse({}))

    render(<TimetableCard />)
    const lectures = within((await screen.findByRole("heading", { name: "Lectures" })).closest("section")!)
    expect(screen.getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent)).toEqual(["Lectures", "Tutorials", "Labs"])

    // One 08:00 row holds both kinds, and classes at the same time stay in the same cell.
    const rows = lectures.getAllByRole("row").slice(1)
    expect(rows).toHaveLength(1)
    expect(within(rows[0]).getByRole("rowheader")).toHaveTextContent("08:0009:20")
    const cells = within(rows[0]).getAllByRole("cell")
    expect(cells[1]).toHaveTextContent("ELEC1 Course ELEC1, Elective")
    expect(cells[4]).toHaveTextContent("CORE1")
    expect(cells[4]).toHaveTextContent("ELEC2 Course ELEC2, Elective")
    // The row runs to 09:20, so the shorter class states its own time.
    expect(cells[4]).toHaveTextContent("Until 08:50")

    // Only the code is on screen; the name is there for screen readers and on hover.
    expect(within(cells[1]).getByText("Course ELEC1, Elective")).toHaveClass("sr-only")

    // On a phone each class has the whole line, so its name is on screen with the code.
    fireEvent.click(screen.getByRole("button", { name: /^Tuesday/ }))
    const phone = within(screen.getByRole("group", { name: "Day" }).parentElement!)
    expect(phone.getByText("Course LAB1")).toBeVisible()
    expect(phone.getByText("LAB1")).toBeVisible()
    expect(phone.getByText("Course ELEC1")).toBeVisible()

    // Tutorials and labs say their own time.
    const labs = within(screen.getByRole("heading", { name: "Labs" }).closest("section")!)
    expect(labs.getByTitle(/^LAB1, Course LAB1/)).toHaveTextContent("14:00 – 16:00")
    expect(labs.queryByTitle(/TUT1/)).toBeNull()

    const bar = (title: RegExp) => screen.getByTitle(title).querySelector("span[aria-hidden]")
    expect(bar(/CORE1, Course CORE1, Core/)).toHaveClass("bg-primary")
    expect(bar(/LAB1, Course LAB1, Core/)).toHaveClass("bg-primary")
    expect(bar(/ELEC1, Course ELEC1, Elective/)).toHaveClass("bg-quiet")
    expect(bar(/TUT1, Course TUT1, Elective/)).toHaveClass("bg-quiet")
  })

  it("keeps structured calendar-action SSE events over regex text-delta matches regardless of arrival order", async () => {
    mockSessionValue(useSession, "student")
    const structuredAction = {
      type: "confirmation_required",
      provider: "google_calendar",
      action: "sync_timetable",
      message: "Confirm syncing 6 classes to Google Calendar?",
    }

    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url.startsWith("/api/auth/history")) return jsonResponse({ threads: [], activeThreadId: null })
      if (url === "/api/chat") {
        return sseResponse([
          { type: "text-delta", delta: "I've started syncing your 6 timetable classes to Google Calendar in the background." },
          { type: "calendar-action", action: structuredAction },
        ])
      }
      return jsonResponse({}, 200)
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    await act(async () => { await result.current.handleSendMessage("Sync my timetable") })

    await waitFor(() => {
      const last = result.current.messages[result.current.messages.length - 1]
      expect(last?.role).toBe("assistant")
      expect(last?.calendar_action).toEqual(structuredAction)
    })
  })
})
