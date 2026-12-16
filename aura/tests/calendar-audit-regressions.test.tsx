import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

vi.mock("next-auth", () => ({ getServerSession: vi.fn() }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("@/lib/api/backend", () => ({ backendUrl: (p: string) => `http://backend${p}` }))
vi.mock("@/lib/db/chat-db", () => ({
  HistoryStoreError: class HistoryStoreError extends Error {},
  saveThreadsForUser: vi.fn(async () => ({ ok: true })),
  getThreadsForUser: vi.fn(async () => []),
}))
vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

import { getServerSession } from "next-auth"
import { signSessionInternalJwt, verifyInternalJwt } from "@/lib/auth/internal-jwt"
import { GET as syncGet, POST as syncPost, DELETE as syncDelete } from "@/app/api/calendar/timetable/sync/route"
import { GET as goalsGet } from "@/app/api/calendar/goals/route"
import { GET as statusGet } from "@/app/api/calendar/status/route"
import { PATCH as sharedEventPatch } from "@/app/api/calendar/shared-events/[eventId]/route"
import { POST as bookingsPost } from "@/app/api/calendar/bookings/route"
import { POST as bookingActionPost } from "@/app/api/calendar/bookings/[bookingId]/action/route"
import { PUT as policiesPut } from "@/app/api/calendar/policies/route"
import { POST as sharedEventsPost } from "@/app/api/calendar/shared-events/route"
import { GET as timetableMeGet } from "@/app/api/timetable/me/route"
import { POST as historyPost } from "@/app/api/auth/history/route"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import { useCalendarBookings } from "@/hooks/use-calendar-bookings"
import { StudentAcademicDashboard } from "@/components/features/dashboard/StudentAcademicDashboard"
import { TimetableCard } from "@/components/features/dashboard/TimetableCard"
import { FacultyCalendarDashboard } from "@/components/features/dashboard/FacultyCalendarDashboard"
import { BookingsDashboardPanel } from "@/components/features/dashboard/BookingsDashboardPanel"
import { SharedEventsPanel } from "@/components/features/dashboard/SharedEventsPanel"
import { FacultyAvailabilityPanel } from "@/components/features/settings/FacultyAvailabilityPanel"
import { GroupMeetingSchedulerModal } from "@/components/features/dashboard/GroupMeetingSchedulerModal"
import { BookingConfirmationCard } from "@/components/features/chat-ui/BookingConfirmationCard"

const jsonRes = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })

describe("Calendar & Timetable full-stack audit regressions", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.stubGlobal("fetch", vi.fn())
    vi.mocked(useSession).mockReturnValue({
      data: { user: { role: "student", erpId: "STU1", name: "Student One" } },
      status: "authenticated",
    } as never)
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation(() => ({
        matches: false,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it("signSessionInternalJwt forwards all 10 verified claims cleanly", () => {
    expect(signSessionInternalJwt(null)).toBeNull()
    expect(signSessionInternalJwt({ role: "student", erpId: "" })).toBeNull()

    const token = signSessionInternalJwt({
      role: "student",
      erpId: "202401001",
      department: "ICT",
      email: "stu@dau.ac.in",
      fullName: "Aarav Patel",
      currentYear: 2,
      currentSem: 4,
      currentSec: "B",
      currentLabGroup: "G2",
      facultyInitials: undefined,
    })
    expect(token).toBeTruthy()
    const verified = verifyInternalJwt(token!)
    expect(verified).toMatchObject({
      role: "student",
      erpId: "202401001",
      department: "ICT",
      email: "stu@dau.ac.in",
      fullName: "Aarav Patel",
      currentYear: 2,
      currentSem: 4,
      currentSec: "B",
      currentLabGroup: "G2",
    })
  })

  it("maps backend TimeoutError to HTTP 504 across calendar-proxy and custom BFF routes", async () => {
    vi.mocked(getServerSession).mockResolvedValue({
      user: { erpId: "FAC1", role: "faculty", email: "fac1@dau.ac.in" },
    } as never)
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {})
    vi.mocked(global.fetch).mockRejectedValue(new DOMException("Backend timed out", "TimeoutError"))

    const proxyRes = await policiesPut(
      new Request("https://aura.example/api/calendar/policies", {
        method: "PUT",
        body: JSON.stringify({ buffer_minutes: 10 }),
      }),
    )
    expect(proxyRes.status).toBe(504)

    const ttRes = await timetableMeGet(new Request("https://aura.example/api/timetable/me"))
    expect(ttRes.status).toBe(504)

    const syncRes = await syncGet(new Request("https://aura.example/api/calendar/timetable/sync"))
    expect(syncRes.status).toBe(504)
    expect(warnSpy).toHaveBeenCalled()
    warnSpy.mockRestore()
  })

  it("forwards full Zod schemas across policies, bookings, shared-events, and timetable sync", async () => {
    vi.mocked(getServerSession).mockResolvedValue({
      user: { erpId: "FAC1", role: "faculty", email: "fac1@dau.ac.in", department: "ICT" },
    } as never)
    vi.mocked(global.fetch).mockImplementation(async () => jsonRes({ ok: true }))

    // Policy min=15 enforcement on max/default durations & expanded schema fields
    expect(
      (await policiesPut(new Request("https://aura.example", {
        method: "PUT",
        body: JSON.stringify({ max_duration_minutes: 10 }),
      }))).status,
    ).toBe(400)

    const policyOk = await policiesPut(new Request("https://aura.example", {
      method: "PUT",
      body: JSON.stringify({
        working_days: ["mon", "wed", "fri"],
        slot_step_minutes: 15,
        default_duration_minutes: 15,
        require_faculty_approval: false,
        allowed_departments: ["ICT", "CS"],
      }),
    }))
    expect(policyOk.status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toMatchObject({
      working_days: ["mon", "wed", "fri"],
      slot_step_minutes: 15,
      default_duration_minutes: 15,
      require_faculty_approval: false,
      allowed_departments: ["ICT", "CS"],
    })

    // Timetable sync scope/subject_code and unsync keep_events forwarding
    expect(
      (await syncPost(new Request("https://aura.example", {
        method: "POST",
        body: JSON.stringify({ scope: "subject", subject_code: "IT301" }),
      }))).status,
    ).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toEqual({
      scope: "subject",
      subject_code: "IT301",
    })

    expect(
      (await syncDelete(new Request("https://aura.example/api/calendar/timetable/sync?keep_events=true", {
        method: "DELETE",
      }))).status,
    ).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("?keep_events=true")

    // Bookings create & action new optional fields
    expect(
      (await bookingsPost(new Request("https://aura.example", {
        method: "POST",
        body: JSON.stringify({
          title: "Office Hours",
          host_query: "Dr. Patel",
          start_at: "2026-12-20T14:00:00+05:30",
          timezone: "Asia/Kolkata",
          proposal_only: true,
          sync_to_google: false,
        }),
      }))).status,
    ).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toMatchObject({
      host_query: "Dr. Patel",
      proposal_only: true,
      sync_to_google: false,
    })

    expect(
      (await bookingActionPost(new Request("https://aura.example", {
        method: "POST",
        body: JSON.stringify({
          action: "reschedule",
          expected_revision: 3,
          new_start_at: "2026-12-21T15:00:00+05:30",
          notes: "Moved to afternoon",
          sync_to_google: true,
        }),
      }), { params: Promise.resolve({ bookingId: "bkg_1" }) })).status,
    ).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toMatchObject({
      expected_revision: 3,
      new_start_at: "2026-12-21T15:00:00+05:30",
      notes: "Moved to afternoon",
      sync_to_google: true,
    })

    // Shared events cohort targeting + timezone
    expect(
      (await sharedEventsPost(new Request("https://aura.example", {
        method: "POST",
        body: JSON.stringify({
          title: "Midsem Review",
          visibility: "cohort",
          target_year: 2,
          target_sem: 4,
          target_sec: "A",
          timezone: "Asia/Kolkata",
          start_at: "2026-12-22T10:00:00+05:30",
          end_at: "2026-12-22T11:00:00+05:30",
        }),
      }))).status,
    ).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toMatchObject({
      target_year: 2,
      target_sem: 4,
      target_sec: "A",
      timezone: "Asia/Kolkata",
    })
  })

  it("ignores initial SSE snapshots so GET fetches are never aborted and reconnects with backoff", async () => {
    vi.useFakeTimers()
    const goalListeners: Record<string, (ev?: Event) => void> = {}
    const bookingListeners: Record<string, (ev?: Event) => void> = {}
    const esInstances: Array<{ url: string; close: ReturnType<typeof vi.fn>; onerror: (() => void) | null }> = []

    const MockES = vi.fn(function (this: {
      addEventListener: (e: string, cb: (ev?: Event) => void) => void
      close: ReturnType<typeof vi.fn>
      onerror: (() => void) | null
      onopen: (() => void) | null
      onmessage: ((ev?: Event) => void) | null
    }, url: string) {
      const target = url.includes("/goals/") ? goalListeners : bookingListeners
      this.addEventListener = (e, cb) => { target[e] = cb }
      this.close = vi.fn()
      this.onerror = null
      this.onopen = null
      this.onmessage = null
      esInstances.push({ url, close: this.close, onerror: null })
      const idx = esInstances.length - 1
      Object.defineProperty(this, "onerror", {
        set(fn) { esInstances[idx].onerror = fn },
        get() { return esInstances[idx].onerror },
      })
    })
    vi.stubGlobal("EventSource", MockES)

    let goalFetches = 0
    let bookingFetches = 0
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/calendar/goals") {
        goalFetches += 1
        return jsonRes({ goals: [], pending_approvals: [], recommendations: [], notifications: [], action_history: [], automation_policy: null })
      }
      if (url === "/api/calendar/bookings") {
        bookingFetches += 1
        return jsonRes({ bookings: [] })
      }
      if (url.startsWith("/api/calendar/notifications")) {
        return jsonRes({ notifications: [] })
      }
      return jsonRes({})
    })

    const gHook = renderHook(() => useSchedulingGoals({ enabled: true }))
    const bHook = renderHook(() => useCalendarBookings({ enabled: true }))

    await act(async () => {
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(goalFetches).toBe(1)
    expect(bookingFetches).toBe(1)

    // Snapshot event payloads must NOT trigger redundant refetch()
    act(() => {
      goalListeners.goal_progress_updated?.(new MessageEvent("goal_progress_updated", {
        data: JSON.stringify({ type: "goal_progress_updated", snapshot: true }),
      }))
      bookingListeners.booking_proposed?.(new MessageEvent("booking_proposed", {
        data: JSON.stringify({ type: "calendar_snapshot", snapshot: true }),
      }))
    })
    expect(goalFetches).toBe(1)
    expect(bookingFetches).toBe(1)

    // Mutating event triggers refetch, and error triggers exponential backoff reconnect (3s)
    await act(async () => {
      goalListeners.goal_created?.(new MessageEvent("goal_created", { data: JSON.stringify({ goal_id: "g1" }) }))
      await Promise.resolve()
    })
    expect(goalFetches).toBe(2)

    const initialCount = esInstances.length
    act(() => {
      esInstances[0].onerror?.()
    })
    expect(esInstances[0].close).toHaveBeenCalled()
    act(() => {
      vi.advanceTimersByTime(3_000)
    })
    expect(esInstances.length).toBeGreaterThan(initialCount)

    gHook.unmount()
    bHook.unmount()
  })

  it("does not open goals SSE when StudentAcademicDashboard is on the timetable tab and does not abort in-flight goals fetch on tab switch", async () => {
    const openedEsUrls: string[] = []
    vi.stubGlobal("EventSource", vi.fn(function (this: { addEventListener: () => void; close: () => void }, url: string) {
      openedEsUrls.push(url)
      this.addEventListener = vi.fn()
      this.close = vi.fn()
    }))

    let resolveGoals: ((res: Response) => void) | undefined
    let abortedGoals = 0
    let goalsFetchCount = 0

    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      if (url === "/api/timetable/me") {
        return jsonRes({ cohort: { year: 2, sem: 4, sec: "A" }, timetable: [] })
      }
      if (url === "/api/calendar/status") return jsonRes({ status: "not_connected" })
      if (url === "/api/calendar/goals") {
        goalsFetchCount += 1
        init?.signal?.addEventListener("abort", () => { abortedGoals += 1 })
        return new Promise<Response>((resolve) => { resolveGoals = resolve })
      }
      return jsonRes({})
    })

    render(<StudentAcademicDashboard userName="Aarav" storageScope="stu_1" />)
    await waitFor(() => expect(screen.getByText("My Timetable")).toBeInTheDocument())
    expect(openedEsUrls).not.toContain("/api/calendar/goals/events")
    expect(goalsFetchCount).toBe(1)

    fireEvent.click(screen.getByRole("tab", { name: /Goals & Automation/i }))
    await waitFor(() => expect(openedEsUrls).toContain("/api/calendar/goals/events"))
    expect(abortedGoals).toBe(0)
    expect(goalsFetchCount).toBe(1)

    await act(async () => {
      resolveGoals?.(jsonRes({ goals: [], pending_approvals: [], recommendations: [], notifications: [], action_history: [], automation_policy: null }))
      await Promise.resolve()
      await Promise.resolve()
    })
  })

  it("forwards refresh=true on GET /api/calendar/goals, PATCH fields on shared-events/[eventId], and signal on status route", async () => {
    vi.mocked(getServerSession).mockResolvedValue({
      user: { erpId: "FAC1", role: "faculty", email: "fac1@dau.ac.in", department: "ICT" },
    } as never)
    vi.mocked(global.fetch).mockImplementation(async () => jsonRes({ ok: true }))

    const gRes = await goalsGet(new Request("https://aura.example/api/calendar/goals?status=ACTIVE&refresh=true"))
    expect(gRes.status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("/calendar/goals?status=ACTIVE&refresh=true")

    const ac = new AbortController()
    const stRes = await statusGet(new Request("https://aura.example/api/calendar/status", { signal: ac.signal }))
    expect(stRes.status).toBe(200)
    expect(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.signal).toBeDefined()

    const pRes = await sharedEventPatch(
      new Request("https://aura.example/api/calendar/shared-events/ev_1", {
        method: "PATCH",
        body: JSON.stringify({
          title: "Updated Lab Briefing",
          visibility_scope: "cohort",
          target_year: 3,
          target_sem: 5,
          target_sec: "A",
          timezone: "Asia/Kolkata",
        }),
      }),
      { params: Promise.resolve({ eventId: "ev_1" }) },
    )
    expect(pRes.status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toMatchObject({
      visibility_scope: "cohort",
      target_year: 3,
      target_sem: 5,
      target_sec: "A",
      timezone: "Asia/Kolkata",
    })
  })

  it("keeps FacultyCalendarDashboard schedule visible with Retry banner if background refetch fails", async () => {
    let callNum = 0
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input) === "/api/timetable/me") {
        callNum += 1
        if (callNum === 1) {
          return jsonRes({
            cohort: {},
            timetable: [{
              id: "f1", day_of_week: 0, day: "Monday",
              start_time: "10:00", end_time: "11:00",
              course_code: "IT401", course_name: "Distributed Systems",
              session_type: "lecture", room: "CEP-202", is_custom: false,
            }],
          })
        }
        return jsonRes({ error: "Backend timed out" }, 504)
      }
      return jsonRes({})
    })

    render(<FacultyCalendarDashboard userName="Prof. Gupta" onSelectPrompt={vi.fn()} />)
    await waitFor(() => expect(screen.getByText(/Distributed Systems/i)).toBeInTheDocument())

    act(() => {
      window.dispatchEvent(new Event("focus"))
    })
    await waitFor(() => expect(screen.getByText(/Backend timed out/i)).toBeInTheDocument())
    expect(screen.getByText(/Distributed Systems/i)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /^Retry$/i })).toBeInTheDocument()
  })

  it("keeps loaded dashboard panels visible during background refreshes instead of flashing Loading", async () => {
    // TimetableCard mobile view defaults to today's weekday (0=Mon..4=Fri, weekends->0)
    // in India time, whatever the time zone of the machine running the test.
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
        if (ttCall === 1) {
          return jsonRes({
            cohort: { year: 2, sem: 4, sec: "A" },
            lab_groups_available: ["G1", "G2"],
            timetable: [mockSlot],
          })
        }
        return new Promise<Response>((resolve) => { resolveSecondTimetable = resolve })
      }
      if (url === "/api/calendar/status") return jsonRes({ status: "connected" })
      return jsonRes({})
    })

    render(<TimetableCard />)
    await waitFor(() => expect(screen.getAllByText(/Operating Systems/i).length).toBeGreaterThan(0))

    // Background refetch via window focus keeps Operating Systems visible and shows non-blocking Updating...
    act(() => {
      window.dispatchEvent(new Event("focus"))
    })
    await waitFor(() => expect(screen.getByText(/Updating/i)).toBeInTheDocument())
    expect(screen.getAllByText(/Operating Systems/i).length).toBeGreaterThan(0)
    expect(screen.queryByText(/Loading classes/i)).not.toBeInTheDocument()

    await act(async () => {
      resolveSecondTimetable?.(jsonRes({
        cohort: { year: 2, sem: 4, sec: "A" },
        timetable: [mockSlot],
      }))
      await Promise.resolve()
      await Promise.resolve()
    })
  })

  it("keeps FacultyCalendarDashboard, BookingsDashboardPanel, SharedEventsPanel, and FacultyAvailabilityPanel responsive & aligned", async () => {
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/timetable/me") return jsonRes({ cohort: {}, timetable: [] })
      if (url === "/api/calendar/bookings") return jsonRes({ bookings: [] })
      if (url.startsWith("/api/calendar/notifications")) return jsonRes({ notifications: [] })
      if (url === "/api/calendar/shared-events") return jsonRes({ events: [], can_create: false })
      if (url === "/api/calendar/availability/rules") return jsonRes({ rules: [] })
      if (url === "/api/calendar/policies") {
        return jsonRes({
          default_duration_minutes: 30, buffer_minutes: 10, min_notice_minutes: 60,
          max_horizon_days: 30, cancellation_deadline_minutes: 60, auto_confirm_office_hours: false,
          working_hours_start: "09:00", working_hours_end: "18:00",
        })
      }
      return jsonRes({})
    })

    const { unmount: u1 } = render(<FacultyCalendarDashboard userName="Prof. Gupta" onSelectPrompt={vi.fn()} />)
    await waitFor(() => expect(screen.getByText(/No linked classes found/i)).toBeInTheDocument())
    u1()

    const { unmount: u2 } = render(<BookingsDashboardPanel enabled />)
    await waitFor(() => expect(screen.getByText(/No bookings match this filter yet/i)).toBeInTheDocument())
    u2()

    const { unmount: u3 } = render(<SharedEventsPanel enabled />)
    await waitFor(() => expect(screen.getByText(/No shared campus events scheduled/i)).toBeInTheDocument())
    u3()

    render(<FacultyAvailabilityPanel enabled />)
    const durInput = await screen.findByLabelText(/Default Duration \(min\)/i)
    expect(durInput).toHaveAttribute("min", "15")
  })

  it("renders GroupMeetingSchedulerModal & BookingConfirmationCard participant fields + preserves them in history Zod", async () => {
    const searchDirectory = vi.fn(async () => [{ erp_id: "FAC1", role: "faculty", full_name: "Dr. Patel", display_name: "Dr. Patel" }])
    const findCommonSlots = vi.fn(async () => ({
      completeness: "complete",
      warnings: [],
      candidates: [{
        slot_index: 0,
        date: "2026-12-20",
        start_time: "14:00",
        end_time: "14:30",
        start_at: "2026-12-20T14:00:00+05:30",
        end_at: "2026-12-20T14:30:00+05:30",
        duration_minutes: 30,
        score: 95,
        available_count: 2,
        total_count: 2,
        required_available: true,
        completeness: "complete",
        rank_reasons: ["All participants free"],
        participant_availability: [
          { erp_id: "FAC1", display_name: "Dr. Patel", state: "free" },
          { erp_id: "STU2", name: "Riya", availability_state: "tentative" },
        ],
      }],
    }))

    render(
      <GroupMeetingSchedulerModal
        submitting={false}
        onSearchDirectory={searchDirectory as never}
        onFindCommonSlots={findCommonSlots as never}
        onCreateGroupMeeting={vi.fn(async () => null)}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: /^Search$/i }))
    await waitFor(() => expect(screen.getByRole("button", { name: /\+ Required/i })).toBeInTheDocument())
    fireEvent.click(screen.getByRole("button", { name: /\+ Required/i }))
    fireEvent.click(screen.getByRole("button", { name: /Find Common/i }))
    await waitFor(() => {
      expect(screen.getByText("Dr. Patel: free")).toBeInTheDocument()
      expect(screen.getByText("Riya: tentative")).toBeInTheDocument()
    })

    render(
      <BookingConfirmationCard
        action={{
          type: "booking",
          event_title: "BTP Review",
          booking_id: "bkg_1",
          booking_revision: 2,
          booking_status: "rescheduled",
          participants: [
            { participant_erp_id: "FAC1", display_name: "Prof. Patel", rsvp_status: "accepted" },
            { erp_id: "STU2", full_name: "Riya Shah" },
            { participant_email: "guest@dau.ac.in" },
          ],
        }}
      />,
    )
    expect(screen.getByText(/Prof\. Patel · accepted/)).toBeInTheDocument()
    expect(screen.getByText("Riya Shah")).toBeInTheDocument()
    expect(screen.getByText("guest@dau.ac.in")).toBeInTheDocument()

    // History route Zod validation preserves normalized + legacy participant keys
    vi.mocked(getServerSession).mockResolvedValue({
      user: { email: "stu@dau.ac.in", erpId: "STU1", role: "student" },
    } as never)
    const { saveThreadsForUser } = await import("@/lib/db/chat-db")
    const histRes = await historyPost(new Request("https://aura.example/api/auth/history", {
      method: "POST",
      body: JSON.stringify({
        threads: [{
          id: "t1",
          title: "Reschedule",
          updatedAt: Date.now(),
          messages: [{
            id: "m1",
            role: "assistant",
            content: "Rescheduled",
            calendar_action: {
              type: "booking",
              event_title: "BTP Review",
              booking_id: "bkg_1",
              booking_status: "rescheduled",
              participants: [
                { erp_id: "FAC1", display_name: "Prof. Patel", full_name: "Prof. Patel" },
                { participant_erp_id: "STU2", participant_email: "stu2@dau.ac.in" },
              ],
            },
          }],
        }],
      }),
    }))
    expect(histRes.status).toBe(200)
    const savedArg = vi.mocked(saveThreadsForUser).mock.calls.at(-1)?.[1] as Array<{
      messages: Array<{ calendar_action?: { participants?: Array<Record<string, unknown>> } }>
    }>
    expect(savedArg[0].messages[0].calendar_action?.participants?.[0]).toMatchObject({
      erp_id: "FAC1",
      display_name: "Prof. Patel",
      full_name: "Prof. Patel",
    })
    expect(savedArg[0].messages[0].calendar_action?.participants?.[1]).toMatchObject({
      participant_erp_id: "STU2",
      participant_email: "stu2@dau.ac.in",
    })
  })
})
