import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

vi.mock("next-auth", () => ({ getServerSession: vi.fn() }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("@/lib/api/backend", () => ({ backendUrl: (p: string) => `http://backend${p}` }))
vi.mock("@/lib/auth/internal-jwt", () => ({
  signInternalJwt: () => "signed-student",
  signSessionInternalJwt: (u: { erpId?: string | null; role?: string } | null | undefined) =>
    u?.erpId && u?.role ? "signed-student" : null,
}))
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
import { POST as chatPost } from "@/app/api/chat/route"
import { POST as historyPost } from "@/app/api/auth/history/route"
import { GET as getGoals, POST as createGoalRoute } from "@/app/api/calendar/goals/route"
import { GET as getGoalEvents } from "@/app/api/calendar/goals/events/route"
import { GET as getGoalById, PATCH as patchGoalRoute } from "@/app/api/calendar/goals/[goalId]/route"
import { POST as goalActionRoute } from "@/app/api/calendar/goals/[goalId]/action/route"
import { POST as markNotifReadRoute } from "@/app/api/calendar/goals/notifications/[notificationId]/read/route"
import {
  GET as getPrefsRoute,
  PUT as putPrefsRoute,
  DELETE as deletePrefsRoute,
} from "@/app/api/calendar/scheduling-preferences/route"
import { POST as resetLearnedRoute } from "@/app/api/calendar/scheduling-preferences/reset-learned/route"
import { GET as getPolicyRoute, PUT as putPolicyRoute } from "@/app/api/calendar/automation-policy/route"
import { POST as disablePolicyRoute } from "@/app/api/calendar/automation-policy/disable/route"
import { CalendarPlanCard } from "@/components/features/chat-ui/CalendarPlanCard"
import { GoalRecommendationsPanel } from "@/components/features/dashboard/GoalRecommendationsPanel"
import { AutomationPolicySelector } from "@/components/features/settings/AutomationPolicySelector"
import { SchedulingPreferencesPanel } from "@/components/features/settings/SchedulingPreferencesPanel"
import { StudentAcademicDashboard } from "@/components/features/dashboard/StudentAcademicDashboard"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import type { CalendarActionData, GoalDashboardData } from "@/lib/chat-types"

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

function mockStudentSession() {
  vi.mocked(useSession).mockReturnValue({
    data: {
      user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", department: "ICT" },
      expires: "9999-12-31T23:59:59.999Z",
    },
    status: "authenticated",
    update: vi.fn(),
  })
}

const SAMPLE_DASHBOARD: GoalDashboardData = {
  goals: [
    {
      goal_id: "goal-ml-1",
      title: "ML Revision Plan",
      description: "Complete 10h before exam",
      target_minutes: 600,
      completed_minutes: 240,
      scheduled_minutes: 180,
      remaining_minutes: 360,
      priority: 5,
      automation_level: 1,
      status: "ACTIVE",
      current_revision: 2,
      deadline_at: "2026-12-18T23:59:00Z",
      last_evaluated_at: "2026-12-12T10:00:00Z",
      event_refs: [
        { event_id: "ev-1", title: "ML Session 1", date: "2026-12-13", start_time: "18:00", end_time: "20:00" },
      ],
    },
    {
      goal_id: "goal-dbms-2",
      title: "DBMS Practice",
      target_minutes: 180,
      completed_minutes: 60,
      scheduled_minutes: 0,
      priority: 3,
      automation_level: 0,
      status: "PAUSED",
      current_revision: 1,
    },
    {
      goal_id: "goal-os-3",
      title: "OS Past Papers",
      target_minutes: 120,
      completed_minutes: 120,
      scheduled_minutes: 0,
      priority: 2,
      automation_level: 0,
      status: "COMPLETED",
      current_revision: 1,
    },
  ],
  pending_approvals: [
    {
      goal_id: "goal-ml-1",
      revision: 2,
      trigger_type: "calendar_conflict",
      status: "pending",
      approval_status: "pending",
      reason_summary: "Moved session due to overlapping lab event.",
      decision_metadata: {
        summary: "Evening slot avoids lab conflict and matches evening study preference.",
        reason_codes: ["NO_TIMETABLE_CONFLICT", "MATCHED_EVENING_BIAS"],
        matched_constraints: ["Evening preference", "15m lecture buffer"],
        unmet_constraints: [],
        affected_existing_events: ["CS301 Lab"],
      },
      plan_snapshot: {
        objective: "Reschedule ML Session 2",
        plan_items: [
          {
            action_id: "a1",
            action_type: "create_event",
            title: "ML Session 2",
            date: "2026-12-14",
            start_time: "19:00",
            end_time: "21:00",
            duration_minutes: 120,
            conflict_status: "clear",
          },
        ],
      },
    },
    {
      goal_id: "goal-dbms-2",
      revision: 4,
      trigger_type: "optimization",
      status: "pending",
      approval_status: "pending",
      reason_summary: "Spread workload across two days.",
      plan_snapshot: { objective: "Rebalance DBMS", plan_items: [] },
    },
  ],
  recommendations: [
    {
      finding_type: "unscheduled_gap",
      severity: "warning",
      title: "Short by 3h before Friday",
      description: "Two evening slots are open before your ML deadline.",
      affected_dates: ["2026-12-15"],
      suggested_action: "Schedule a 2h session on Tuesday evening.",
    },
  ],
  notifications: [
    {
      notification_id: "notif-1",
      goal_id: "goal-ml-1",
      kind: "replan_required",
      severity: "warning",
      title: "Replan ready for ML Revision Plan",
      body: "An external calendar event overlapped your original slot.",
    },
  ],
  action_history: [
    {
      id: 1,
      goal_id: "goal-ml-1",
      action_type: "replan_proposed",
      status: "completed",
      summary: "Proposed revision 2 after conflict check",
      created_at: "2026-12-12T10:05:00Z",
    },
  ],
  automation_policy: {
    automation_level: 1,
    automation_disabled: false,
    advanced_automation_allowed: false,
  },
}

describe("Calendar Phase 3 frontend dashboard, settings, SSE & BFF", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    global.fetch = vi.fn()
    Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: vi.fn() })
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    })
  })

  it("renders accessible dashboard tabs, validates goal form (title/hours/deadline), filters, edits constraints, and handles lifecycle + approvals", async () => {
    const calls: Array<{ url: string; method: string; body?: string }> = []
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined })
      if (url === "/api/timetable/me") return jsonResponse({ cohort: { year: 3, sem: 6, sec: "A" }, timetable: [] })
      if (url === "/api/calendar/status") return jsonResponse({ linked: true, can_sync_timetable: true })
      if (url === "/api/calendar/goals" && method === "GET") return jsonResponse(SAMPLE_DASHBOARD)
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
    fireEvent.click(goalsTab)
    expect(goalsTab).toHaveAttribute("aria-selected", "true")

    await waitFor(() => expect(screen.getByText("ML Revision Plan")).toBeInTheDocument())
    expect(screen.getByText(/4h \/ 10h completed \(40%\)/)).toBeInTheDocument()
    expect(screen.getByText("Pending Approvals (2)")).toBeInTheDocument()
    expect(screen.getByText("Replan ready for ML Revision Plan")).toBeInTheDocument()
    expect(screen.getByText("Short by 3h before Friday")).toBeInTheDocument()

    // Status filter tabs
    fireEvent.click(screen.getByRole("button", { name: "COMPLETED" }))
    expect(screen.getByText("OS Past Papers")).toBeInTheDocument()
    expect(screen.queryByText("ML Revision Plan")).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "ALL" }))
    expect(screen.getByText("ML Revision Plan")).toBeInTheDocument()

    // Goal creation validation: empty title, negative hours, past deadline, valid submission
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
    await waitFor(() =>
      expect(calls.some((c) => c.url === "/api/calendar/goals" && c.method === "POST")).toBe(true),
    )

    // Edit constraints (PATCH)
    fireEvent.click(screen.getAllByRole("button", { name: "Edit Constraints" })[0])
    fireEvent.change(screen.getByLabelText("Target hours"), { target: { value: "12" } })
    fireEvent.click(screen.getByRole("button", { name: "Save" }))
    await waitFor(() =>
      expect(calls.some((c) => c.url === "/api/calendar/goals/goal-ml-1" && c.method === "PATCH")).toBe(true),
    )

    // Pause, Resume, Approve (rev 2), Reject (rev 4), Cancel, Dismiss notification, Toggle History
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

  it("renders SchedulingPreferencesPanel & AutomationPolicySelector, accepts/resets learned overrides, resets defaults, switches levels, and disables automation", async () => {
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
          learned_overrides: [
            { field: "preferred_session_minutes", suggested_value: 90, observation_count: 3, message: "You consistently select 90m sessions." },
          ],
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

    // Accept learned suggestion
    fireEvent.click(screen.getByRole("button", { name: "Accept" }))
    await waitFor(() =>
      expect(calls.some((c) => c.url === "/api/calendar/scheduling-preferences" && c.method === "PUT" && c.body?.includes('"preferred_session_minutes":90'))).toBe(true),
    )
    await waitFor(() => expect(screen.getByRole("button", { name: "Save Scheduling Preferences" })).toBeEnabled())

    // Update days + Save Preferences
    fireEvent.click(screen.getByRole("button", { name: "Tue" }))
    fireEvent.click(screen.getByRole("button", { name: "Save Scheduling Preferences" }))
    await waitFor(() =>
      expect(calls.filter((c) => c.url === "/api/calendar/scheduling-preferences" && c.method === "PUT").length).toBeGreaterThanOrEqual(2),
    )
    await waitFor(() => expect(screen.getByRole("button", { name: "Reset Learned" })).toBeEnabled())

    // Reset Learned & Reset to Defaults
    fireEvent.click(screen.getByRole("button", { name: "Reset Learned" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/scheduling-preferences/reset-learned")).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Reset to Defaults" })).toBeEnabled())
    fireEvent.click(screen.getByRole("button", { name: "Reset to Defaults" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/scheduling-preferences" && c.method === "DELETE")).toBe(true))
    await waitFor(() => expect(level0).toBeEnabled())

    // Level 0, Level 2 switching + Disable Automation
    fireEvent.click(level0)
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/automation-policy" && c.body?.includes('"automation_level":0'))).toBe(true))
    await waitFor(() => expect(level2).toBeEnabled())
    fireEvent.click(level2)
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/automation-policy" && c.body?.includes('"automation_level":2'))).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Disable Automation" })).toBeEnabled())
    fireEvent.click(screen.getByRole("button", { name: "Disable Automation" }))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/calendar/automation-policy/disable")).toBe(true))

    // Level 3 renders only when advanced_automation_allowed=true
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

  it("renders grounded explanation, goal progress, partial_failure & approval_required in CalendarPlanCard", () => {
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
      goal_progress: {
        completed_minutes: 120,
        scheduled_minutes: 180,
        target_minutes: 600,
        remaining_minutes: 480,
        status: "ACTIVE",
      },
      explanation: {
        summary: "Recommended 18:00–20:00 because it is free after lectures.",
        reason_codes: ["FREE_AFTER_LECTURE"],
        matched_constraints: ["Evening preference"],
        unmet_constraints: ["Max daily cap tight on Friday"],
        affected_existing_events: [],
      },
      recommendations: [
        {
          finding_type: "overload",
          severity: "warning",
          title: "Friday is near daily limit",
          description: "Consider spreading 1h to Saturday.",
          affected_dates: ["2026-12-18"],
        },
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
  })

  it("handles Phase 3 SSE phases, EventSource fallback, BFF auth checks across all routes, and history nullish fields", async () => {
    mockStudentSession()
    const dispatched: string[] = []
    const origDispatch = window.dispatchEvent.bind(window)
    vi.spyOn(window, "dispatchEvent").mockImplementation((ev) => {
      dispatched.push(ev.type)
      return origDispatch(ev)
    })

    const observedSteps: string[] = []
    const encoder = new TextEncoder()
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const phase of ["goal_created", "evaluating", "recommendation_ready", "replanning", "partial_failure"]) {
          controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: "calendar-status", phase })}\n\n`))
        }
        controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: "text-delta", delta: "Replanned." })}\n\n`))
        controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: "calendar-action", action: { type: "calendar_plan", task_id: "t1", plan_revision: 1, phase: "approval_required", goal_id: "g1" } })}\n\ndata: [DONE]\n\n`))
        controller.close()
      },
    })

    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/auth/history") return jsonResponse({ threads: [] })
      if (url === "/api/settings/llm-keys") return jsonResponse({ quota: { remaining: 5, ownKey: false } })
      if (url === "/api/chat") return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } })
      if (url === "/api/calendar/goals") return jsonResponse(SAMPLE_DASHBOARD)
      return jsonResponse({}, 404)
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    await act(async () => {
      await result.current.handleSendMessage("Replan my ML goal")
    })
    if (result.current.thinkingStep) observedSteps.push(result.current.thinkingStep)
    expect(dispatched).toContain("aura:calendar-goals-changed")

    // Verify EventSource error closes cleanly without throwing or spamming console.error
    const closeSpy = vi.fn()
    const listeners: Record<string, () => void> = {}
    const MockES = vi.fn(function (this: { addEventListener: (e: string, cb: () => void) => void; close: () => void; onerror: (() => void) | null; onmessage: (() => void) | null }) {
      this.addEventListener = (e: string, cb: () => void) => { listeners[e] = cb }
      this.close = closeSpy
      this.onerror = null
      this.onmessage = null
      queueMicrotask(() => {
        listeners.goal_created?.()
        this.onerror?.()
      })
    })
    vi.stubGlobal("EventSource", MockES)
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {})
    const { unmount } = renderHook(() => useSchedulingGoals({ enabled: true }))
    await waitFor(() => expect(closeSpy).toHaveBeenCalled())
    expect(errSpy).not.toHaveBeenCalled()
    unmount()
    vi.unstubAllGlobals()

    // BFF auth guard: unauthenticated AND guest rejected 401 across all Phase 3 routes
    for (const sess of [null, { user: { role: "guest", erpId: "guest-1" } }]) {
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await getPrefsRoute()).status).toBe(401)
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await resetLearnedRoute()).status).toBe(401)
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await getPolicyRoute()).status).toBe(401)
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await disablePolicyRoute()).status).toBe(401)
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await getGoals(new Request("https://aura.example/api/calendar/goals"))).status).toBe(401)
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await getGoalById(new Request("https://aura.example"), { params: Promise.resolve({ goalId: "g1" }) })).status).toBe(401)
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await markNotifReadRoute(new Request("https://aura.example", { method: "POST" }), { params: Promise.resolve({ notificationId: "n1" }) })).status).toBe(401)
      vi.mocked(getServerSession).mockResolvedValueOnce(sess as never)
      expect((await getGoalEvents(new Request("https://aura.example/api/calendar/goals/events"))).status).toBe(401)
    }

    // Authenticated BFF forwarding & Zod validation
    vi.mocked(getServerSession).mockResolvedValue({ user: { email: "s1@dau.ac.in", erpId: "S1", role: "student" } } as never)
    global.fetch = vi.fn().mockImplementation(async (input) => {
      if (String(input).endsWith("/chat/stream")) {
        return new Response(
          `data: ${JSON.stringify({ type: "text-delta", delta: "Approved" })}\n\ndata: [DONE]\n\n`,
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        )
      }
      return jsonResponse({ ok: true })
    })

    expect((await deletePrefsRoute()).status).toBe(200)
    expect((await putPrefsRoute(new Request("https://aura.example", { method: "PUT", body: JSON.stringify({ avoid_late_night: true }) }))).status).toBe(200)
    expect((await putPolicyRoute(new Request("https://aura.example", { method: "PUT", body: JSON.stringify({ automation_level: 9 }) }))).status).toBe(400)
    expect((await createGoalRoute(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ title: "Study ML", target_minutes: 300 }) }))).status).toBe(200)
    expect((await patchGoalRoute(new Request("https://aura.example", { method: "PATCH", body: JSON.stringify({ priority: 4 }) }), { params: Promise.resolve({ goalId: "g1" }) })).status).toBe(200)
    expect((await goalActionRoute(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ action: "drop_all" }) }), { params: Promise.resolve({ goalId: "g1" }) })).status).toBe(400)
    expect((await goalActionRoute(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ action: "approve", revision: 2 }) }), { params: Promise.resolve({ goalId: "g1" }) })).status).toBe(200)

    const histRes = await historyPost(
      new Request("https://aura.example/api/auth/history", {
        method: "POST",
        body: JSON.stringify({
          threads: [
            {
              id: "thr-p3",
              title: "Goal",
              messages: [
                {
                  role: "assistant",
                  content: "Approval required",
                  calendar_action: {
                    type: "calendar_plan",
                    task_id: "t1",
                    plan_revision: 1,
                    phase: "approval_required",
                    goal_id: "g1",
                    goal_revision: null,
                    automation_level: 1,
                    goal_progress: null,
                    explanation: null,
                    recommendations: [{ finding_type: "gap", severity: "info", title: "Tip", description: "Free slot", affected_dates: [], suggested_action: null }],
                  },
                },
              ],
            },
          ],
        }),
      }),
    )
    expect(histRes.status).toBe(200)

    const chatRes = await chatPost(
      new Request("https://aura.example/api/chat", {
        method: "POST",
        body: JSON.stringify({
          question: "Approve calendar plan",
          calendarAction: { taskId: "t1", planRevision: 1, decision: "approve", goalId: "g1", goalRevision: null },
        }),
      }),
    )
    expect(chatRes.status).toBe(200)

    // SSE proxy route streams backend /calendar/goals/events verbatim
    vi.mocked(global.fetch).mockResolvedValueOnce(
      new Response("event: goal_created\ndata: {\"goal_id\":\"g1\"}\n\n", {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    )
    const sseRes = await getGoalEvents(new Request("https://aura.example/api/calendar/goals/events"))
    expect(sseRes.status).toBe(200)
    expect(sseRes.headers.get("Content-Type")).toContain("text/event-stream")
    expect(await sseRes.text()).toContain("event: goal_created")

    // History route accepts omitted affected_dates & null citations[].title
    const histNullRes = await historyPost(
      new Request("https://aura.example/api/auth/history", {
        method: "POST",
        body: JSON.stringify({
          threads: [
            {
              id: "thr-p3-nulls",
              title: "Omitted dates & null title",
              messages: [
                {
                  role: "assistant",
                  content: "See recommendations",
                  calendar_action: {
                    type: "calendar_plan",
                    task_id: "t2",
                    plan_revision: 1,
                    recommendations: [{ finding_type: "gap", severity: "info", title: "Tip", description: "Open window" }],
                  },
                  citations: [{ file: "syllabus.md", title: null }],
                },
              ],
            },
          ],
        }),
      }),
    )
    expect(histNullRes.status).toBe(200)
  })

  it("renders critical/success notification severities, hides empty explanation box, handles delete items, and opens single EventSource on dashboard", async () => {
    const esCalls: string[] = []
    const MockES = vi.fn(function (this: { addEventListener: () => void; close: () => void; onerror: null; onmessage: null }, url: string) {
      esCalls.push(url)
      this.addEventListener = vi.fn()
      this.close = vi.fn()
      this.onerror = null
      this.onmessage = null
    })
    vi.stubGlobal("EventSource", MockES)

    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/timetable/me") return jsonResponse({ cohort: { year: 3, sem: 6, sec: "A" }, timetable: [] })
      if (url === "/api/calendar/status") return jsonResponse({ linked: true, can_sync_timetable: true })
      if (url === "/api/calendar/goals") return jsonResponse(SAMPLE_DASHBOARD)
      return jsonResponse({}, 404)
    })

    const { unmount } = render(<StudentAcademicDashboard userName="Meet" storageScope="s1" />)
    fireEvent.click(screen.getByRole("tab", { name: /Goals & Automation/i }))
    await waitFor(() => expect(screen.getByText("ML Revision Plan")).toBeInTheDocument())
    expect(esCalls).toHaveLength(1)
    unmount()
    vi.unstubAllGlobals()

    const { container } = render(
      <GoalRecommendationsPanel
        pendingApprovals={[
          {
            goal_id: "g-del",
            revision: 3,
            trigger_type: "cleanup",
            status: "pending",
            approval_status: "pending",
            decision_metadata: {
              summary: "",
              reason_codes: [],
              matched_constraints: [],
              unmet_constraints: [],
              affected_existing_events: [],
            },
            plan_snapshot: {
              objective: "Remove obsolete session",
              plan_items: [
                {
                  action_id: "del-1",
                  action_type: "delete_event",
                  title: "Old ML Session",
                  date: "",
                  start_time: "",
                  end_time: "",
                  duration_minutes: 0,
                  conflict_status: "clear",
                },
              ],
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
    expect(screen.getByText("OAuth expired").closest("div")?.parentElement?.className).toContain("border-theme-red/30")
    expect(screen.getByText("Goal completed").closest("div")?.parentElement?.className).toContain("border-green-500/30")
    expect(screen.getByText("Old ML Session")).toBeInTheDocument()
    expect(container.querySelector(".lucide-sparkles")).toBeNull()
  })
})
