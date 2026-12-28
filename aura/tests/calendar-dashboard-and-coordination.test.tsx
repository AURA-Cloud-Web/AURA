import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

import { BookingConfirmationCard } from "@/components/features/chat-ui/BookingConfirmationCard"
import { CalendarPlanCard } from "@/components/features/chat-ui/CalendarPlanCard"
import { MessageList } from "@/components/features/chat-ui/MessageList"
import { BookingsDashboardPanel } from "@/components/features/dashboard/BookingsDashboardPanel"
import { FacultyCalendarDashboard } from "@/components/features/dashboard/FacultyCalendarDashboard"
import { GoalRecommendationsPanel } from "@/components/features/dashboard/GoalRecommendationsPanel"
import { GroupMeetingSchedulerModal } from "@/components/features/dashboard/GroupMeetingSchedulerModal"
import { SharedEventsPanel } from "@/components/features/dashboard/SharedEventsPanel"
import { StudentAcademicDashboard } from "@/components/features/dashboard/StudentAcademicDashboard"
import { AutomationPolicySelector } from "@/components/features/settings/AutomationPolicySelector"
import { FacultyAvailabilityPanel } from "@/components/features/settings/FacultyAvailabilityPanel"
import { SchedulingPreferencesPanel } from "@/components/features/settings/SchedulingPreferencesPanel"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { useCalendarBookings } from "@/hooks/use-calendar-bookings"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import type { CalendarActionData, CalendarPlanPhase } from "@/lib/chat-types"
import { renderWithDocumentViewer } from "./helpers/dom-utils"
import {
  installMockEventSource,
  jsonResponse,
  mockSessionValue,
  SAMPLE_BOOKING,
  SAMPLE_CALENDAR_PLAN,
  SAMPLE_GOAL_DASHBOARD,
  sseResponse,
  stubDomEnvironment,
} from "./helpers/test-utils"

describe("CalendarPlanCard & BookingConfirmationCard", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    stubDomEnvironment()
  })

  it.each([
    ["plan_ready", "Plan ready"],
    ["waiting_for_clarification", "Waiting for clarification"],
    ["waiting_for_confirmation", "Waiting for confirmation"],
    ["executing", "Executing"],
    ["verifying", "Verifying"],
    ["completed", "Completed"],
    ["partially_completed", "Partially completed"],
    ["failed", "Failed"],
    ["cancelled", "Cancelled"],
  ] as [CalendarPlanPhase, string][])("renders settled CalendarPlanCard state %s", (phase, label) => {
    render(
      <CalendarPlanCard
        action={{
          ...SAMPLE_CALENDAR_PLAN,
          phase,
          clarification: phase === "waiting_for_clarification"
            ? { missing_fields: ["Exam date"], prompt: "Which day is your ML exam?" }
            : undefined,
          verification_summary: phase === "completed" || phase === "partially_completed"
            ? { verified_count: 1, total_count: 2, notes: ["Session 1 verified"], complete: phase === "completed" }
            : undefined,
        }}
        onDecision={vi.fn()}
      />,
    )
    expect(screen.getByText(label)).toBeInTheDocument()
  })

  it("renders Plan Preview fields, locks duplicate Confirm, and dispatches Cancel/Modify/Alternatives", () => {
    const onDecision = vi.fn()
    const { rerender } = render(<CalendarPlanCard action={SAMPLE_CALENDAR_PLAN} onDecision={onDecision} />)
    expect(screen.getByText("ML Revision Session 1")).toBeInTheDocument()
    expect(screen.getByText(/14:00 – 16:00 \(2h\)/)).toBeInTheDocument()
    expect(screen.getByText(/Primary calendar/)).toBeInTheDocument()
    expect(screen.getByText("clear")).toBeInTheDocument()
    expect(screen.getByText("2 events affected")).toBeInTheDocument()
    expect(screen.getByText("Free 2h window after afternoon lab")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Confirm" }))
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }))
    expect(onDecision).toHaveBeenCalledTimes(1)
    expect(onDecision).toHaveBeenLastCalledWith({ taskId: "task-123", planRevision: 1, decision: "confirm" })

    rerender(<CalendarPlanCard action={{ ...SAMPLE_CALENDAR_PLAN, plan_revision: 2 }} onDecision={onDecision} />)
    fireEvent.click(screen.getByRole("button", { name: "Modify" }))
    fireEvent.change(screen.getByLabelText("Describe plan changes"), { target: { value: "Move to Friday" } })
    fireEvent.click(screen.getByRole("button", { name: "Apply changes" }))
    expect(onDecision).toHaveBeenLastCalledWith({ taskId: "task-123", planRevision: 2, decision: "modify", note: "Move to Friday" })

    rerender(<CalendarPlanCard action={{ ...SAMPLE_CALENDAR_PLAN, plan_revision: 3 }} onDecision={onDecision} />)
    fireEvent.click(screen.getByRole("button", { name: /2026-12-14/ }))
    expect(onDecision).toHaveBeenLastCalledWith({ taskId: "task-123", planRevision: 3, decision: "alternatives", slotIndex: 0 })

    rerender(<CalendarPlanCard action={{ ...SAMPLE_CALENDAR_PLAN, plan_revision: 4 }} onDecision={onDecision} />)
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    expect(onDecision).toHaveBeenLastCalledWith({ taskId: "task-123", planRevision: 4, decision: "cancel" })
  })

  it("renders grounded explanation, goal progress, availability_summary, and Approve/partial_failure states", () => {
    const onDecision = vi.fn()
    const action: CalendarActionData = {
      type: "calendar_plan",
      task_id: "t-p3",
      plan_revision: 3,
      phase: "approval_required",
      goal_id: "goal-ml-1",
      goal_revision: 3,
      automation_level: 1,
      objective: "ML Revision Replan",
      goal_progress: { completed_minutes: 120, scheduled_minutes: 180, target_minutes: 600, remaining_minutes: 480, status: "ACTIVE" },
      explanation: {
        summary: "Recommended 18:00–20:00 because it is free after lectures.",
        reason_codes: ["FREE_AFTER_LECTURE"],
        matched_constraints: ["Evening preference"],
        unmet_constraints: ["Max daily cap tight on Friday"],
        affected_existing_events: [],
      },
      recommendations: [
        { finding_type: "overload", severity: "warning", title: "Friday is near daily limit", description: "Consider spreading 1h to Saturday.", affected_dates: ["2026-12-18"] },
      ],
    }

    const { rerender } = render(<CalendarPlanCard action={action} onDecision={onDecision} />)
    expect(screen.getByText("Approval required")).toBeInTheDocument()
    expect(screen.getByText(/Goal Progress \(ACTIVE\)/)).toBeInTheDocument()
    expect(screen.getByText("✓ Evening preference")).toBeInTheDocument()
    expect(screen.getByText("! Max daily cap tight on Friday")).toBeInTheDocument()
    expect(screen.getByText("Friday is near daily limit")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Confirm" }))
    expect(onDecision).toHaveBeenCalledWith({
      taskId: "t-p3",
      planRevision: 3,
      decision: "confirm",
      goalId: "goal-ml-1",
      goalRevision: 3,
    })

    rerender(<CalendarPlanCard action={{ ...action, phase: "partial_failure" }} />)
    expect(screen.getByText("Partial failure")).toBeInTheDocument()

    const groupDecision = vi.fn()
    render(
      <CalendarPlanCard
        action={{
          type: "calendar_plan",
          task_id: "t-group",
          plan_revision: 1,
          phase: "approval_required",
          objective: "Schedule team meeting",
          location: "CEP 202",
          availability_summary: {
            total_participants: 3,
            available_count: 3,
            required_available: true,
            completeness: "complete",
            status_label: "3/3 participants free",
            privacy_note: "Private titles hidden",
          },
          alternatives: [{
            slot_index: 0,
            date: "2026-12-17",
            start_time: "15:00",
            end_time: "16:00",
            duration_minutes: 60,
            label: "Top Ranked",
            available_count: 3,
            total_count: 3,
            required_available: true,
            rank_reasons: ["No class overlap"],
          }],
        }}
        onDecision={groupDecision}
      />,
    )
    expect(screen.getByText("3/3 participants free")).toBeInTheDocument()
    expect(screen.getByText("Private titles hidden")).toBeInTheDocument()
    expect(screen.getByText(/3\/3 free/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(groupDecision).toHaveBeenCalledWith({ taskId: "t-group", planRevision: 1, decision: "approve" })
  })

  it("renders interactive BookingConfirmationCard decisions, participant labels, fallback prompt, and failed state", () => {
    const onDecision = vi.fn()
    const onPromptAction = vi.fn()

    const { rerender } = render(
      <BookingConfirmationCard
        action={{
          type: "appointment_booking",
          task_id: "t-bkg",
          plan_revision: 1,
          booking_id: "bkg-chat-1",
          booking_status: "pending_confirmation",
          booking_revision: 1,
          event_title: "Advising Meeting",
          date: "2026-12-16",
          time: "14:00–14:30",
          duration_minutes: 30,
          faculty_name: "Prof. Gupta",
          location: "Room 214",
          meeting_link: "https://meet.google.com/xyz",
          completeness: "partial",
        }}
        onDecision={onDecision}
        onPromptAction={onPromptAction}
      />,
    )

    expect(screen.getByText("Pending confirmation")).toBeInTheDocument()
    expect(screen.getByText("Advising Meeting")).toBeInTheDocument()
    expect(screen.getByText(/Availability data: partial/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }))
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }))
    expect(onDecision).toHaveBeenCalledTimes(1)
    expect(onDecision).toHaveBeenCalledWith({
      taskId: "t-bkg",
      planRevision: 1,
      decision: "confirm",
      bookingId: "bkg-chat-1",
      bookingRevision: 1,
    })

    rerender(
      <BookingConfirmationCard
        action={{
          type: "booking_confirmation",
          plan_hash: "hash-p4",
          booking_id: "bkg-chat-2",
          booking_status: "confirmed",
          booking_revision: 2,
          date: "2026-12-16",
          duration_minutes: 45,
          event_title: "Group Project Sync",
        }}
        onDecision={onDecision}
        onPromptAction={onPromptAction}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Reschedule" }))
    fireEvent.change(screen.getByLabelText("Reschedule date"), { target: { value: "2026-12-18" } })
    fireEvent.change(screen.getByLabelText("Reschedule time"), { target: { value: "15:15" } })
    fireEvent.change(screen.getByLabelText("Reschedule note"), { target: { value: "Prefer afternoon" } })
    fireEvent.click(screen.getByRole("button", { name: "Apply Reschedule" }))
    expect(onDecision).toHaveBeenLastCalledWith({
      planHash: "hash-p4",
      decision: "reschedule",
      bookingId: "bkg-chat-2",
      bookingRevision: 2,
      startAt: "2026-12-18T15:15:00",
      endAt: "2026-12-18T16:00:00",
      reason: "Prefer afternoon",
      note: "Prefer afternoon",
    })

    rerender(
      <BookingConfirmationCard
        action={{ type: "booking", booking_id: "bkg-chat-3", booking_status: "confirmed", event_title: "Fallback Sync" }}
        onPromptAction={onPromptAction}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    expect(onPromptAction).toHaveBeenCalledWith("Cancel booking bkg-chat-3")

    rerender(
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

    rerender(<BookingConfirmationCard action={{ type: "booking", status: "failed", event_title: "Failed Booking" }} />)
    expect(screen.getByText("Calendar event could not be created")).toBeInTheDocument()
  })
})

describe("Goals, Preferences & Student Dashboard UI", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    window.history.replaceState(null, "", "/")
    global.fetch = vi.fn()
    mockSessionValue(useSession, "student")
    stubDomEnvironment()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("renders dashboard tabs, validates goal form, filters, edits constraints, and handles lifecycle + approvals", async () => {
    const calls: Array<{ url: string; method: string; body?: string }> = []
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined })
      if (url === "/api/timetable/me") return jsonResponse({ cohort: { year: 3, sem: 6, sec: "A" }, timetable: [] })
      if (url === "/api/calendar/status") return jsonResponse({ linked: true, can_sync_timetable: true })
      if (url === "/api/calendar/goals" && method === "GET") return jsonResponse(SAMPLE_GOAL_DASHBOARD)
      if (url === "/api/calendar/goals" && method === "POST") return jsonResponse({ goal_id: "goal-new" }, 201)
      if (url === "/api/calendar/goals/goal-ml-1" && method === "PATCH") return jsonResponse({ ok: true })
      if (url.includes("/action") && method === "POST") return jsonResponse({ ok: true })
      if (url.includes("/read") && method === "POST") return jsonResponse({ ok: true })
      if (url === "/api/calendar/automation-policy/disable") return jsonResponse({ automation_level: 0, automation_disabled: true })
      return jsonResponse({}, 404)
    })

    render(<StudentAcademicDashboard userName="Meet" storageScope="s1" />)

    const timetableTab = screen.getByRole("tab", { name: /Timetable/i })
    const goalsTab = screen.getByRole("tab", { name: /Goals & Automation/i })
    expect(timetableTab).toHaveAttribute("aria-selected", "true")
    expect(goalsTab).toHaveAttribute("aria-selected", "false")
    expect(screen.getByRole("tab", { name: /Appointments & Meetings/i })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: /Campus Events/i })).toBeInTheDocument()
    fireEvent.click(goalsTab)
    expect(goalsTab).toHaveAttribute("aria-selected", "true")

    await waitFor(() => expect(screen.getByText("ML Revision Plan")).toBeInTheDocument())
    expect(screen.getByText(/4h \/ 10h completed \(40%\)/)).toBeInTheDocument()
    expect(screen.getByText("Pending Approvals (2)")).toBeInTheDocument()
    expect(screen.getByText("Replan ready for ML Revision Plan")).toBeInTheDocument()
    expect(screen.getByText("Short by 3h before Friday")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "COMPLETED" }))
    expect(screen.getByText("OS Past Papers")).toBeInTheDocument()
    expect(screen.queryByText("ML Revision Plan")).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "ALL" }))
    expect(screen.getByText("ML Revision Plan")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: /New Goal/i }))
    fireEvent.click(screen.getByRole("button", { name: "Create Goal" }))
    expect(screen.getByText(/at least 3 characters/i)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText("Goal Title"), { target: { value: "DSA Practice" } })
    fireEvent.change(screen.getByLabelText("Target Hours"), { target: { value: "-2" } })
    fireEvent.click(screen.getByRole("button", { name: "Create Goal" }))
    expect(screen.getByText(/between 1 and 200/i)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText("Target Hours"), { target: { value: "8" } })
    fireEvent.change(screen.getByLabelText("Deadline (optional)"), { target: { value: "2020-01-01" } })
    fireEvent.click(screen.getByRole("button", { name: "Create Goal" }))
    expect(screen.getByText(/valid future date/i)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText("Deadline (optional)"), { target: { value: "" } })
    fireEvent.click(screen.getByRole("button", { name: "Create Goal" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/goals" && c.method === "POST")).toBe(true))

    fireEvent.click(screen.getAllByRole("button", { name: "Edit Constraints" })[0])
    fireEvent.change(screen.getByLabelText("Target hours"), { target: { value: "12" } })
    fireEvent.click(screen.getByRole("button", { name: "Save" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/goals/goal-ml-1" && c.method === "PATCH")).toBe(true))

    fireEvent.click(screen.getByRole("button", { name: "Pause" }))
    await waitFor(() => expect(calls.some((c) => c.body?.includes('"pause"'))).toBe(true))
    fireEvent.click(screen.getByRole("button", { name: "Resume" }))
    await waitFor(() => expect(calls.some((c) => c.body?.includes('"resume"'))).toBe(true))
    fireEvent.click(screen.getAllByRole("button", { name: "Approve" })[0])
    await waitFor(() => expect(calls.some((c) => c.body === JSON.stringify({ action: "approve", revision: 2 }))).toBe(true))
    fireEvent.click(screen.getAllByRole("button", { name: "Reject" })[1])
    await waitFor(() => expect(calls.some((c) => c.body === JSON.stringify({ action: "reject", revision: 4 }))).toBe(true))
    fireEvent.click(screen.getAllByRole("button", { name: "Cancel Goal" })[0])
    await waitFor(() => expect(calls.some((c) => c.body?.includes('"cancel"'))).toBe(true))

    fireEvent.click(screen.getByRole("button", { name: /Dismiss Replan ready/i }))
    fireEvent.click(screen.getByRole("button", { name: /Action History & Replanning Log/i }))
    expect(screen.getByText(/Proposed revision 2 after conflict check/)).toBeInTheDocument()
  }, 15_000)

  it("does not open goals SSE on timetable tab and avoids aborting in-flight goals fetch on tab switch", async () => {
    const esHandle = installMockEventSource()
    let resolveGoals: ((res: Response) => void) | undefined
    let abortedGoals = 0
    let goalsFetchCount = 0

    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      if (url === "/api/timetable/me") return jsonResponse({ cohort: { year: 2, sem: 4, sec: "A" }, timetable: [] })
      if (url === "/api/calendar/status") return jsonResponse({ status: "not_connected" })
      if (url === "/api/calendar/goals") {
        goalsFetchCount += 1
        init?.signal?.addEventListener("abort", () => { abortedGoals += 1 })
        return new Promise<Response>((resolve) => { resolveGoals = resolve })
      }
      return jsonResponse({})
    })

    const { unmount } = render(<StudentAcademicDashboard userName="Aarav" storageScope="stu_1" />)
    await waitFor(() => expect(screen.getByText("My Timetable")).toBeInTheDocument())
    expect(esHandle.instances.map((i) => i.url)).not.toContain("/api/calendar/goals/events")
    expect(goalsFetchCount).toBe(1)

    fireEvent.click(screen.getByRole("tab", { name: /Goals & Automation/i }))
    await waitFor(() => expect(esHandle.instances.map((i) => i.url)).toContain("/api/calendar/goals/events"))
    expect(esHandle.instances.filter((i) => i.url === "/api/calendar/goals/events")).toHaveLength(1)
    expect(abortedGoals).toBe(0)
    expect(goalsFetchCount).toBe(1)

    await act(async () => {
      resolveGoals?.(jsonResponse({ goals: [], pending_approvals: [], recommendations: [], notifications: [], action_history: [], automation_policy: null }))
      await Promise.resolve()
      await Promise.resolve()
    })
    unmount()
  })

  it("renders SchedulingPreferencesPanel & AutomationPolicySelector, manages learned overrides, defaults, and levels", async () => {
    const calls: Array<{ url: string; method: string; body?: string }> = []
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined })
      if (url === "/api/calendar/scheduling-preferences" && method === "GET") {
        return jsonResponse({
          preferred_days: ["Monday", "Wednesday"],
          preferred_windows: [{ start_time: "18:00", end_time: "21:00" }],
          morning_evening_bias: "evening",
          min_break_minutes: 15,
          max_daily_study_minutes: 240,
          preferred_session_minutes: 60,
          max_sessions_per_day: 3,
          avoid_late_night: true,
          late_night_cutoff_hour: 22,
          lecture_buffer_minutes: 15,
          exam_priority_weight: 1.5,
          blocked_windows: [],
          learned_overrides: [{ field: "preferred_session_minutes", suggested_value: 90, observation_count: 3, message: "You consistently select 90m sessions." }],
        })
      }
      if (url === "/api/calendar/automation-policy" && method === "GET") {
        return jsonResponse({ automation_level: 1, automation_disabled: false, advanced_automation_allowed: false })
      }
      if (url === "/api/calendar/scheduling-preferences" && (method === "PUT" || method === "DELETE")) return jsonResponse({ ok: true })
      if (url === "/api/calendar/scheduling-preferences/reset-learned") return jsonResponse({ ok: true })
      if (url === "/api/calendar/automation-policy" && method === "PUT") return jsonResponse({ automation_level: 2, automation_disabled: false })
      if (url === "/api/calendar/automation-policy/disable") return jsonResponse({ automation_level: 0, automation_disabled: true })
      return jsonResponse({}, 404)
    })

    render(<SchedulingPreferencesPanel enabled={true} />)
    await waitFor(() => expect(screen.getByText(/You consistently select 90m sessions/)).toBeInTheDocument())

    const level0 = screen.getByRole("radio", { name: /Level 0/i })
    const level1 = screen.getByRole("radio", { name: /Level 1/i })
    const level2 = screen.getByRole("radio", { name: /Level 2/i })
    expect(level1).toHaveAttribute("aria-checked", "true")
    expect(screen.queryByRole("radio", { name: /Level 3/i })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/scheduling-preferences" && c.method === "PUT" && c.body?.includes('"preferred_session_minutes":90'))).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Save Scheduling Preferences" })).toBeEnabled())

    fireEvent.click(screen.getByRole("button", { name: "Tue" }))
    fireEvent.click(screen.getByRole("button", { name: "Save Scheduling Preferences" }))
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/calendar/scheduling-preferences" && c.method === "PUT").length).toBeGreaterThanOrEqual(2))
    await waitFor(() => expect(screen.getByRole("button", { name: "Reset Learned" })).toBeEnabled())

    fireEvent.click(screen.getByRole("button", { name: "Reset Learned" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/scheduling-preferences/reset-learned")).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Reset to Defaults" })).toBeEnabled())
    fireEvent.click(screen.getByRole("button", { name: "Reset to Defaults" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/scheduling-preferences" && c.method === "DELETE")).toBe(true))
    await waitFor(() => expect(level0).toBeEnabled())

    fireEvent.click(level0)
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/automation-policy" && c.body?.includes('"automation_level":0'))).toBe(true))
    await waitFor(() => expect(level2).toBeEnabled())
    fireEvent.click(level2)
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/automation-policy" && c.body?.includes('"automation_level":2'))).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Disable Automation" })).toBeEnabled())
    fireEvent.click(screen.getByRole("button", { name: "Disable Automation" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/automation-policy/disable")).toBe(true))

    render(
      <AutomationPolicySelector
        policy={{ automation_level: 3, automation_disabled: false, advanced_automation_allowed: true }}
        saving={false}
        onSelectLevel={vi.fn()}
        onDisableAll={vi.fn()}
      />,
    )
    expect(screen.getByRole("radio", { name: /Level 3/i })).toHaveAttribute("aria-checked", "true")
  })

  it("renders critical/success notifications, hides empty explanation box, and shows delete items in GoalRecommendationsPanel", () => {
    const { container } = render(
      <GoalRecommendationsPanel
        pendingApprovals={[
          {
            goal_id: "g-del",
            revision: 3,
            trigger_type: "cleanup",
            status: "pending",
            approval_status: "pending",
            decision_metadata: { summary: "", reason_codes: [], matched_constraints: [], unmet_constraints: [], affected_existing_events: [] },
            plan_snapshot: {
              objective: "Remove obsolete session",
              plan_items: [{ action_id: "del-1", action_type: "delete_event", title: "Old ML Session", date: "", start_time: "", end_time: "", duration_minutes: 0, conflict_status: "clear" }],
            },
          },
        ]}
        recommendations={[]}
        notifications={[
          { notification_id: "n-crit", kind: "oauth_reauth_required", severity: "critical", title: "OAuth expired", body: "Reconnect Google Calendar." },
          { notification_id: "n-ok", kind: "goal_completed", severity: "success", title: "Goal completed", body: "All sessions finished." },
        ]}
        actionHistory={[]}
        busyGoalId={null}
        onGoalAction={vi.fn(async () => true)}
        onDismissNotification={vi.fn(async () => {})}
      />,
    )
    expect(screen.getByText("OAuth expired").closest("div")?.parentElement?.className).toContain("border-red-200")
    expect(screen.getByText("Goal completed").closest("div")?.parentElement?.className).toContain("border-emerald-200")
    expect(screen.getByText("Old ML Session")).toBeInTheDocument()
    expect(container.querySelector(".lucide-sparkles")).toBeNull()
  })
})

describe("Bookings, Group Scheduler, Shared Events & Faculty Dashboard UI", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
    mockSessionValue(useSession, "student")
    stubDomEnvironment()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("supports student appointment booking, group scheduler privacy, lifecycle actions, and shared event RSVP", async () => {
    const requests: Array<{ url: string; method: string; body?: string }> = []
    let bookingsList = [SAMPLE_BOOKING]
    let bookingSeq = 1

    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      const body = typeof init?.body === "string" ? init.body : undefined
      requests.push({ url, method, body })

      if (url === "/api/calendar/bookings" && method === "GET") return jsonResponse({ bookings: bookingsList })
      if (url === "/api/calendar/notifications?unread_only=true") {
        return jsonResponse({ notifications: [{ notification_id: "n-b1", kind: "booking_proposed", severity: "info", title: "New slot available", body: "Office hours opened." }] })
      }
      if (url.includes("/api/calendar/directory/search")) {
        return jsonResponse({
          results: [
            { erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta", role: "faculty", department: "ICT" },
            { erp_id: "202401002", full_name: "Aarav Patel", role: "student", department: "ICT" },
          ],
        })
      }
      if (url.startsWith("/api/calendar/availability/faculty/FAC_AG1")) {
        return jsonResponse({
          completeness: "partial",
          warnings: ["Google Calendar unlinked for faculty; showing published office hours only."],
          slots: [{ date: "2026-12-16", start_time: "15:00", end_time: "15:30", start_at: "2026-12-16T15:00:00+05:30", end_at: "2026-12-16T15:30:00+05:30", duration_minutes: 30, location: "Room 214" }],
        })
      }
      if (url === "/api/calendar/availability/common-slots") {
        return jsonResponse({
          completeness: "complete",
          warnings: [],
          candidates: [{
            slot_index: 0,
            date: "2026-12-17",
            start_time: "16:00",
            end_time: "16:45",
            start_at: "2026-12-17T16:00:00+05:30",
            end_at: "2026-12-17T16:45:00+05:30",
            duration_minutes: 45,
            score: 96,
            available_count: 2,
            total_count: 2,
            required_available: true,
            completeness: "complete",
            rank_reasons: ["All required participants free", "No lecture buffer conflict"],
            participant_availability: [
              { erp_id: "FAC_AG1", name: "Prof. Abhishek Gupta", availability_state: "free" },
              { erp_id: "202401002", name: "Aarav Patel", availability_state: "tentative" },
            ],
          }],
        })
      }
      if (url === "/api/calendar/bookings" && method === "POST") {
        bookingSeq += 1
        const parsed = JSON.parse(body || "{}") as { title?: string }
        const created = { ...SAMPLE_BOOKING, booking_id: `bkg-${bookingSeq}`, title: parsed.title ?? `Booking ${bookingSeq}` }
        bookingsList = [created, ...bookingsList]
        return jsonResponse(created, 201)
      }
      if (url.startsWith("/api/calendar/bookings/") && url.endsWith("/action")) {
        const parsed = JSON.parse(body || "{}") as { action: string }
        const targetId = url.split("/")[4]
        bookingsList = bookingsList.map((b) =>
          b.booking_id === targetId ? { ...b, status: parsed.action === "confirm" ? "confirmed" : parsed.action === "reschedule" ? "rescheduled" : "cancelled", revision: b.revision + 1 } : b,
        )
        return jsonResponse({ ok: true })
      }
      if (url.startsWith("/api/calendar/bookings/") && url.endsWith("/audit")) {
        return jsonResponse({ entries: [{ id: 1, booking_id: "bkg-1", actor_erp_id: "202401001", action: "proposed", to_status: "pending_confirmation", created_at: "2026-12-15T10:00" }] })
      }
      if (url === "/api/calendar/notifications/n-b1/read") return jsonResponse({ ok: true })
      if (url === "/api/calendar/shared-events" && method === "GET") {
        return jsonResponse({
          can_create: true,
          events: [{ event_id: "ev-1", title: "AI Club Workshop", category: "club_meeting", visibility: "department", start_at: "2026-12-18T16:00:00", end_at: "2026-12-18T17:00:00", has_conflict: true, conflict_summary: "Overlaps IT302 Lab", my_rsvp: null, participant_count: 14, can_edit: false }],
        })
      }
      if (url === "/api/calendar/shared-events/ev-1/rsvp") return jsonResponse({ ok: true })
      return jsonResponse({}, 404)
    })

    render(<BookingsDashboardPanel enabled={true} />)
    await waitFor(() => expect(screen.getByText("BTP Progress Review")).toBeInTheDocument())
    expect(screen.getByText("New slot available")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Dismiss New slot available" }))
    await waitFor(() => expect(requests.some((r) => r.url === "/api/calendar/notifications/n-b1/read")).toBe(true))

    fireEvent.click(screen.getByRole("button", { name: /Book Faculty Appointment/i }))
    fireEvent.change(screen.getByLabelText("Search faculty"), { target: { value: "Abhishek" } })
    fireEvent.click(screen.getByRole("button", { name: "Find Faculty" }))
    await waitFor(() => expect(screen.getByRole("button", { name: /Prof\. Abhishek Gupta/ })).toBeInTheDocument())
    fireEvent.click(screen.getByRole("button", { name: /Prof\. Abhishek Gupta/ }))
    await waitFor(() => expect(screen.getByText(/Google Calendar unlinked for faculty/i)).toBeInTheDocument())
    fireEvent.click(screen.getByRole("button", { name: /15:00 – 15:30/ }))
    fireEvent.change(screen.getByPlaceholderText(/BTP Milestone Review/i), { target: { value: "Mentor Check-in" } })
    fireEvent.click(screen.getByRole("button", { name: "Submit Proposal" }))
    await waitFor(() => expect(requests.some((r) => r.url === "/api/calendar/bookings" && r.method === "POST")).toBe(true))

    fireEvent.click(screen.getByRole("button", { name: /Schedule Group Meeting/i }))
    fireEvent.click(screen.getByRole("button", { name: "Search" }))
    await waitFor(() => expect(screen.getAllByRole("button", { name: "+ Required" }).length).toBeGreaterThan(0))
    fireEvent.click(screen.getAllByRole("button", { name: "+ Required" })[0])
    fireEvent.click(screen.getAllByRole("button", { name: "+ Optional" })[1])
    fireEvent.click(screen.getByRole("button", { name: "Find Common Slots" }))
    await waitFor(() => expect(screen.getByText(/2\/2 available · Score 96/)).toBeInTheDocument())
    expect(screen.getByText(/Prof\. Abhishek Gupta: free/)).toBeInTheDocument()
    expect(screen.getByText(/Aarav Patel: tentative/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /16:00–16:45/ }))
    fireEvent.change(screen.getByLabelText("Group meeting title"), { target: { value: "Project Sync" } })
    fireEvent.click(screen.getByRole("button", { name: "Create Group Meeting" }))
    await waitFor(() => expect(screen.getByText("Project Sync")).toBeInTheDocument())

    fireEvent.click(screen.getAllByRole("button", { name: "Confirm" })[0])
    await waitFor(() => expect(requests.some((r) => r.url.endsWith("/action") && r.body?.includes('"confirm"'))).toBe(true))
    fireEvent.click(screen.getAllByRole("button", { name: "Audit Log" })[0])
    await waitFor(() => expect(screen.getByText("proposed")).toBeInTheDocument())

    render(<SharedEventsPanel enabled={true} />)
    await waitFor(() => expect(screen.getByText("AI Club Workshop")).toBeInTheDocument())
    expect(screen.getByText("Overlaps IT302 Lab")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "going" }))
    await waitFor(() => expect(requests.some((r) => r.url === "/api/calendar/shared-events/ev-1/rsvp")).toBe(true))
  }, 15_000)

  it("covers BookingsDashboardPanel loading/empty/error/reschedule/cancel and empty SharedEventsPanel/FacultyAvailabilityPanel", async () => {
    let resolveFetch!: (r: Response) => void
    const pendingBookings = new Promise<Response>((res) => { resolveFetch = res })
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input) === "/api/calendar/notifications?unread_only=true") return jsonResponse({ notifications: [] })
      return pendingBookings
    })
    const { unmount: uLoad } = render(<BookingsDashboardPanel enabled={true} />)
    expect(screen.getByText(/Loading appointments/i)).toBeInTheDocument()
    await act(async () => { resolveFetch(jsonResponse({ bookings: [] })) })
    await waitFor(() => expect(screen.getByText(/No bookings match this filter/i)).toBeInTheDocument())
    uLoad()

    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input) === "/api/calendar/notifications?unread_only=true") return jsonResponse({ notifications: [] })
      return jsonResponse({ error: "Bookings service offline" }, 502)
    })
    const { unmount: uErr } = render(<BookingsDashboardPanel enabled={true} />)
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Bookings service offline"))
    uErr()

    const calls: string[] = []
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      calls.push(`${init?.method ?? "GET"} ${url}`)
      if (url === "/api/calendar/bookings") return jsonResponse({ bookings: [SAMPLE_BOOKING] })
      if (url.startsWith("/api/calendar/notifications")) return jsonResponse({ notifications: [] })
      if (url === "/api/calendar/bookings/bkg-1/action") return jsonResponse({ ok: true })
      if (url === "/api/calendar/shared-events") return jsonResponse({ events: [], can_create: false })
      if (url === "/api/calendar/availability/rules") return jsonResponse({ rules: [] })
      if (url === "/api/calendar/policies") {
        return jsonResponse({
          default_duration_minutes: 30, buffer_minutes: 10, min_notice_minutes: 60,
          max_horizon_days: 30, cancellation_deadline_minutes: 60, auto_confirm_office_hours: false,
          working_hours_start: "09:00", working_hours_end: "18:00",
        })
      }
      return jsonResponse({}, 404)
    })

    const { unmount: uAct } = render(<BookingsDashboardPanel enabled={true} />)
    await waitFor(() => expect(screen.getByText("BTP Progress Review")).toBeInTheDocument())
    fireEvent.click(screen.getByRole("button", { name: "Reschedule" }))
    fireEvent.change(screen.getByLabelText("New date"), { target: { value: "2026-12-18" } })
    fireEvent.change(screen.getByLabelText("New start time"), { target: { value: "16:30" } })
    fireEvent.change(screen.getByLabelText("Reschedule reason"), { target: { value: "Lab conflict" } })
    fireEvent.click(screen.getByRole("button", { name: "Save New Time" }))
    await waitFor(() => expect(calls.some((c) => c.includes("/api/calendar/bookings/bkg-1/action"))).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled())
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    await waitFor(() => expect(calls.filter((c) => c.includes("/api/calendar/bookings/bkg-1/action")).length).toBe(2))
    uAct()

    const { unmount: uShared } = render(<SharedEventsPanel enabled />)
    await waitFor(() => expect(screen.getByText(/No shared campus events scheduled/i)).toBeInTheDocument())
    uShared()

    render(<FacultyAvailabilityPanel enabled />)
    expect(await screen.findByLabelText(/Default Duration \(min\)/i)).toHaveAttribute("min", "15")
  })

  it("renders FacultyCalendarDashboard tabs, empty state, and keeps schedule visible with Retry on background refetch error", async () => {
    mockSessionValue(useSession, "faculty", { email: "abhishek@dau.ac.in" })
    let callNum = 0
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input) === "/api/timetable/me") {
        callNum += 1
        if (callNum === 1) {
          return jsonResponse({
            cohort: { year: null, sem: null, sec: null },
            timetable: [{
              id: "t1", day_of_week: 0, day: "Monday", start_time: "09:00", end_time: "10:00",
              course_code: "IT302", course_name: "Operating Systems", session_type: "lecture", room: "CEP 101", is_custom: false,
            }],
          })
        }
        return jsonResponse({ error: "Backend timed out" }, 504)
      }
      return jsonResponse({ bookings: [], notifications: [], events: [], rules: [] })
    })

    const { unmount } = render(<FacultyCalendarDashboard userName="Abhishek Gupta" departmentName="ICT" onSelectPrompt={vi.fn()} />)
    await waitFor(() => expect(screen.getByText(/Operating Systems/)).toBeInTheDocument())
    expect(screen.getByRole("tab", { name: /Appointments & Requests/i })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: /Office Hours & Availability/i })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: /Campus Events/i })).toBeInTheDocument()

    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 60_000)
    act(() => { window.dispatchEvent(new Event("focus")) })
    vi.mocked(Date.now).mockRestore()
    await waitFor(() => expect(screen.getByText(/Backend timed out/i)).toBeInTheDocument())
    expect(screen.getByText(/Operating Systems/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /^Retry$/i })).toBeInTheDocument()
    unmount()

    vi.mocked(global.fetch).mockImplementation(async () => jsonResponse({ cohort: {}, timetable: [] }))
    render(<FacultyCalendarDashboard userName="Prof. Gupta" onSelectPrompt={vi.fn()} />)
    await waitFor(() => expect(screen.getByText(/No linked classes found/i)).toBeInTheDocument())
  })

  it("renders GroupMeetingSchedulerModal participant availability with display_name and name fallbacks", async () => {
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
  })
})

describe("Calendar SSE streaming status & EventSource lifecycle", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    global.fetch = vi.fn()
    stubDomEnvironment()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it.each([
    ["planning", "Planning…"],
    ["retrieving_context", "Retrieving calendar context…"],
    ["checking_conflicts", "Checking conflicts…"],
    ["executing", "Executing…"],
    ["verifying", "Verifying…"],
  ])("maps live calendar-status SSE phase %s to %s and keeps StreamingIndicator visible", async (phase, expected) => {
    mockSessionValue(useSession, "student")
    let resolveDone: (r: Response) => void = () => {}
    const encoder = new TextEncoder()
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: "calendar-status", phase })}\n\n`))
        void new Promise<Response>((res) => { resolveDone = res }).then(() => {
          controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: "text-delta", delta: "Done." })}\n\ndata: [DONE]\n\n`))
          controller.close()
        })
      },
    })
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/auth/history") return jsonResponse({ threads: [] })
      if (url === "/api/settings/llm-keys") return jsonResponse({ quota: { remaining: 5, ownKey: false } })
      if (url === "/api/chat") return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } })
      return jsonResponse({}, 404)
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    let sendPromise!: Promise<void>
    await act(async () => { sendPromise = result.current.handleSendMessage("Plan my ML revision") })
    await waitFor(() => expect(result.current.thinkingStep).toBe(expected))

    const { container } = renderWithDocumentViewer(
      <MessageList
        messages={result.current.messages}
        loading={result.current.loading}
        thinkingStep={result.current.thinkingStep}
        activeCitations={[]}
        onRegenerate={vi.fn()}
        onCalendarSyncConfirm={vi.fn()}
      />,
    )
    expect(container.textContent).toContain(expected)
    await act(async () => {
      resolveDone(jsonResponse({}))
      await sendPromise
    })
  })

  it.each([
    [
      "goals",
      "Replan my ML goal",
      ["goal_created", "evaluating", "recommendation_ready", "replanning", "partial_failure"],
      { type: "calendar_plan", task_id: "t1", plan_revision: 1, phase: "approval_required", goal_id: "g1" },
      "aura:calendar-goals-changed",
    ],
    [
      "bookings",
      "Book meeting with Prof. Gupta",
      ["finding_common_slots", "booking_proposed"],
      { type: "appointment_booking", booking_id: "bkg-sse-1", booking_status: "proposed" },
      "aura:calendar-bookings-changed",
    ],
  ])("dispatches %s change events when Phase 3/4 calendar SSE completes", async (_kind, prompt, phases, action, expectedEvent) => {
    mockSessionValue(useSession, "student")
    const dispatched: string[] = []
    const origDispatch = window.dispatchEvent.bind(window)
    vi.spyOn(window, "dispatchEvent").mockImplementation((ev) => {
      dispatched.push(ev.type)
      return origDispatch(ev)
    })

    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/auth/history") return jsonResponse({ threads: [] })
      if (url === "/api/settings/llm-keys") return jsonResponse({ quota: { remaining: 5, ownKey: false } })
      if (url === "/api/chat") {
        return sseResponse([
          ...phases.map((phase) => ({ type: "calendar-status", phase })),
          { type: "text-delta", delta: "Done." },
          { type: "calendar-action", action },
        ])
      }
      return jsonResponse({}, 404)
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    await act(async () => { await result.current.handleSendMessage(prompt) })
    expect(dispatched).toContain(expectedEvent)
  })

  it("ignores initial SSE snapshots, refetches on mutating events, and reconnects cleanly without console errors", async () => {
    vi.useFakeTimers()
    const esHandle = installMockEventSource()
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {})

    let goalFetches = 0
    let bookingFetches = 0
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/calendar/goals") {
        goalFetches += 1
        return jsonResponse({ goals: [], pending_approvals: [], recommendations: [], notifications: [], action_history: [], automation_policy: null })
      }
      if (url === "/api/calendar/bookings") {
        bookingFetches += 1
        return jsonResponse({ bookings: [] })
      }
      if (url.startsWith("/api/calendar/notifications")) return jsonResponse({ notifications: [] })
      return jsonResponse({})
    })

    const gHook = renderHook(() => useSchedulingGoals({ enabled: true }))
    const bHook = renderHook(() => useCalendarBookings({ enabled: true }))

    await act(async () => {
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(goalFetches).toBe(1)
    expect(bookingFetches).toBe(1)

    act(() => {
      esHandle.instances[0].emit("goal_progress_updated", { type: "goal_progress_updated", snapshot: true })
      esHandle.instances[1].emit("booking_proposed", { type: "calendar_snapshot", snapshot: true })
    })
    expect(goalFetches).toBe(1)
    expect(bookingFetches).toBe(1)

    await act(async () => {
      esHandle.instances[0].emit("goal_created", { goal_id: "g1" })
      await Promise.resolve()
    })
    expect(goalFetches).toBe(2)

    const initialCount = esHandle.instances.length
    act(() => { esHandle.instances[0].onerror?.() })
    expect(esHandle.instances[0].close).toHaveBeenCalled()
    expect(errSpy).not.toHaveBeenCalled()

    act(() => { vi.advanceTimersByTime(3_000) })
    expect(esHandle.instances.length).toBeGreaterThan(initialCount)

    gHook.unmount()
    bHook.unmount()
  })
})
