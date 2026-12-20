import { vi } from "vitest"
import type { AppointmentRecord, CalendarActionData, GoalDashboardData } from "@/lib/chat-types"

export type TestUserRole = "student" | "faculty" | "admin" | "guest"

export interface MockUserOverrides {
  email?: string | null
  erpId?: string | null
  role?: TestUserRole
  isAdmin?: boolean
  department?: string | null
  fullName?: string | null
  name?: string | null
  currentYear?: number | null
  currentSem?: number | null
  currentSec?: string | null
  currentLabGroup?: string | null
  facultyInitials?: string | null
}

export function jsonResponse(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  })
}

export function sseResponse(events: Array<Record<string, unknown> | string>): Response {
  const payload = `${events
    .map((event) => `data: ${typeof event === "string" ? event : JSON.stringify(event)}\n\n`)
    .join("")}data: [DONE]\n\n`
  return new Response(payload, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  })
}

export function jsonRequest(url: string, body?: unknown, method = "POST"): Request {
  return new Request(url, {
    method,
    ...(body !== undefined ? { body: typeof body === "string" ? body : JSON.stringify(body) } : {}),
  })
}

export function makeUserSession(role: TestUserRole = "student", overrides: MockUserOverrides = {}) {
  const defaults: Record<TestUserRole, MockUserOverrides> = {
    student: {
      email: "202401001@dau.ac.in",
      erpId: "202401001",
      role: "student",
      department: "ICT",
      fullName: "Student One",
    },
    faculty: {
      email: "faculty@dau.ac.in",
      erpId: "FAC_AG1",
      role: "faculty",
      department: "ICT",
      fullName: "Prof. Abhishek Gupta",
      facultyInitials: "AG1",
    },
    admin: {
      email: "admin@dau.ac.in",
      erpId: "ADM1",
      role: "admin",
      department: "ICT",
      fullName: "Admin User",
    },
    guest: {
      erpId: "GUEST_1",
      role: "guest",
    },
  }
  return {
    user: { ...defaults[role], ...overrides },
    expires: "9999-12-31T23:59:59.999Z",
  }
}

export function mockSessionValue(
  useSessionFn: unknown,
  role: TestUserRole | null,
  overrides: MockUserOverrides = {},
) {
  const mock = vi.mocked(useSessionFn as () => unknown)
  if (!role) {
    mock.mockReturnValue({
      data: null,
      status: "unauthenticated",
      update: vi.fn(),
    })
    return
  }
  mock.mockReturnValue({
    data: makeUserSession(role, overrides),
    status: "authenticated",
    update: vi.fn(),
  })
}

export function stubDomEnvironment() {
  if (typeof window !== "undefined") {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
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
  }
  if (typeof Element !== "undefined") {
    Object.defineProperty(Element.prototype, "scrollIntoView", {
      configurable: true,
      value: vi.fn(),
    })
  }
}

export interface MockEventSourceHandle {
  instances: Array<{
    url: string
    close: ReturnType<typeof vi.fn>
    listeners: Record<string, (ev?: Event) => void>
    onerror: (() => void) | null
    emit: (event: string, data?: unknown) => void
  }>
}

export function installMockEventSource(onConstruct?: (handle: MockEventSourceHandle["instances"][number]) => void): MockEventSourceHandle {
  const handle: MockEventSourceHandle = { instances: [] }
  const MockES = vi.fn(function (
    this: {
      addEventListener: (e: string, cb: (ev?: Event) => void) => void
      close: ReturnType<typeof vi.fn>
      onerror: (() => void) | null
      onopen: (() => void) | null
      onmessage: ((ev?: Event) => void) | null
    },
    url: string,
  ) {
    const entry: MockEventSourceHandle["instances"][number] = {
      url,
      close: vi.fn(),
      listeners: {},
      onerror: null,
      emit: (event: string, data?: unknown) => {
        entry.listeners[event]?.(
          data === undefined ? undefined : new MessageEvent(event, { data: typeof data === "string" ? data : JSON.stringify(data) }),
        )
      },
    }
    this.addEventListener = (e, cb) => {
      entry.listeners[e] = cb
    }
    this.close = entry.close
    this.onopen = null
    this.onmessage = null
    Object.defineProperty(this, "onerror", {
      set(fn: (() => void) | null) {
        entry.onerror = fn
      },
      get() {
        return entry.onerror
      },
    })
    handle.instances.push(entry)
    onConstruct?.(entry)
  })
  vi.stubGlobal("EventSource", MockES)
  return handle
}

export const SAMPLE_CALENDAR_PLAN: CalendarActionData = {
  type: "calendar_plan",
  task_id: "task-123",
  plan_revision: 1,
  phase: "waiting_for_confirmation",
  objective: "Schedule two ML revision sessions before Monday",
  affected_count: 2,
  plan_items: [
    {
      action_id: "act-1",
      action_type: "create_event",
      title: "ML Revision Session 1",
      date: "2026-12-13",
      start_time: "14:00",
      end_time: "16:00",
      duration_minutes: 120,
      calendar_id: "primary",
      conflict_status: "clear",
      reason: "Free 2h window after afternoon lab",
    },
  ],
  alternatives: [
    { slot_index: 0, date: "2026-12-14", start_time: "10:00", end_time: "12:00", duration_minutes: 120, reason: "Morning gap" },
  ],
  warnings: ["Holiday calendar not configured."],
}

export const SAMPLE_BOOKING: AppointmentRecord = {
  booking_id: "bkg-1",
  booking_type: "faculty_appointment",
  title: "BTP Progress Review",
  description: "Discuss architecture draft",
  status: "pending_confirmation",
  revision: 1,
  organizer_erp_id: "202401001",
  organizer_name: "Meet",
  host_erp_id: "FAC_AG1",
  host_name: "Prof. Abhishek Gupta",
  start_at: "2026-12-16T14:00:00+05:30",
  end_at: "2026-12-16T14:30:00+05:30",
  date: "2026-12-16",
  start_time: "14:00",
  end_time: "14:30",
  duration_minutes: 30,
  location: "Faculty Block 2, 214",
  meeting_link: "https://meet.google.com/abc-defg-hij",
  participants: [
    { erp_id: "202401001", full_name: "Meet", rsvp_status: "accepted" },
    { erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta", rsvp_status: "pending" },
  ],
}

export const SAMPLE_GOAL_DASHBOARD: GoalDashboardData = {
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
