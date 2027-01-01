// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import type { NextRequest } from "next/server"
import { jsonRequest, jsonResponse, makeUserSession, SAMPLE_CALENDAR_PLAN, sseResponse } from "./helpers/test-utils"

const state = vi.hoisted(() => ({ session: null as unknown }))
const saveThreadsForUserMock = vi.hoisted(() =>
  vi.fn<(userKey: string, threads: unknown) => Promise<{ ok: boolean }>>(async () => ({ ok: true })),
)

vi.mock("next-auth", () => ({ getServerSession: vi.fn(async () => state.session) }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("@/lib/api/backend", () => ({ backendUrl: (p: string) => `http://backend${p}` }))
vi.mock("@/lib/auth/internal-jwt", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/auth/internal-jwt")>()
  const signInternalJwt = vi.fn((...args: Parameters<typeof actual.signInternalJwt>) => actual.signInternalJwt(...args))
  return {
    ...actual,
    signInternalJwt,
    signSessionInternalJwt: (user: Parameters<typeof actual.signSessionInternalJwt>[0]) =>
      user?.erpId && user?.role
        ? signInternalJwt({
            role: user.role,
            erpId: user.erpId,
            department: user.department ?? undefined,
            email: user.email ?? undefined,
            fullName: user.fullName ?? undefined,
            currentYear: user.currentYear ?? undefined,
            currentSem: user.currentSem ?? undefined,
            currentSec: user.currentSec ?? undefined,
            currentLabGroup: user.currentLabGroup ?? undefined,
            facultyInitials: user.facultyInitials ?? undefined,
          })
        : null,
  }
})
vi.mock("@/lib/db/chat-db", () => ({
  HistoryStoreError: class HistoryStoreError extends Error {},
  saveThreadsForUser: saveThreadsForUserMock,
  getHistoryForUser: vi.fn(async () => ({ threads: [] })),
}))

import { signInternalJwt, signSessionInternalJwt, verifyInternalJwt } from "@/lib/auth/internal-jwt"
import { POST as chatPost } from "@/app/api/chat/route"
import { POST as historyPost } from "@/app/api/auth/history/route"
import { GET as timetableMeGet } from "@/app/api/timetable/me/route"
import { GET as syncGet, POST as syncPost, DELETE as syncDelete } from "@/app/api/calendar/timetable/sync/route"
import { GET as statusGet } from "@/app/api/calendar/status/route"
import { GET as connectGet } from "@/app/api/calendar/connect/route"
import { DELETE as disconnectDelete } from "@/app/api/calendar/disconnect/route"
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
import { GET as directorySearchGet } from "@/app/api/calendar/directory/search/route"
import { GET as rulesGet, PUT as rulesPut } from "@/app/api/calendar/availability/rules/route"
import { DELETE as ruleDelete } from "@/app/api/calendar/availability/rules/[ruleId]/route"
import { GET as facultyAvailGet } from "@/app/api/calendar/availability/faculty/[facultyId]/route"
import { POST as commonSlotsPost } from "@/app/api/calendar/availability/common-slots/route"
import { GET as policiesGet, PUT as policiesPut } from "@/app/api/calendar/policies/route"
import { GET as bookingsGet, POST as bookingsPost } from "@/app/api/calendar/bookings/route"
import { GET as bookingGet, PATCH as bookingPatch } from "@/app/api/calendar/bookings/[bookingId]/route"
import { POST as bookingActionPost } from "@/app/api/calendar/bookings/[bookingId]/action/route"
import { GET as bookingAuditGet } from "@/app/api/calendar/bookings/[bookingId]/audit/route"
import { GET as sharedEventsGet, POST as sharedEventsPost } from "@/app/api/calendar/shared-events/route"
import { PATCH as sharedEventPatch, DELETE as sharedEventDelete } from "@/app/api/calendar/shared-events/[eventId]/route"
import { POST as sharedEventRsvpPost } from "@/app/api/calendar/shared-events/[eventId]/rsvp/route"
import { GET as notifsGet } from "@/app/api/calendar/notifications/route"
import { POST as notifReadPost } from "@/app/api/calendar/notifications/[notificationId]/read/route"
import { GET as eventsSseGet } from "@/app/api/calendar/events/route"

describe("Calendar & Timetable BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    state.session = makeUserSession("student", { erpId: "S1", email: "s1@dau.ac.in" })
    global.fetch = vi.fn(async () => jsonResponse({ ok: true })) as typeof fetch
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it.each([["FAC_ABHIJIT.M", 200], ["FAC_AG1", 200], ["..", 400], ["A..B", 400], ["a/b", 400], ["x".repeat(65), 400]])(
    "answers free times for professor %s with %i", async (facultyId, status) => {
      vi.mocked(global.fetch).mockImplementation(async () => jsonResponse({ slots: [] }))
      const response = await facultyAvailGet(new Request("https://aura.example/x?date=2027-01-20"), { params: Promise.resolve({ facultyId }) })
      expect(response.status).toBe(status)
      if (status === 200) expect(String(vi.mocked(global.fetch).mock.calls[0][0])).toContain(`/calendar/availability/faculty/${facultyId}?date=2027-01-20`)
      else expect(global.fetch).not.toHaveBeenCalled()
    },
  )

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
    expect(verifyInternalJwt(token!)).toMatchObject({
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

  it.each([
    ["unauthenticated", null],
    ["guest", { user: { erpId: "GUEST_1", role: "guest" } }],
  ])("rejects %s requests with 401 across all Phase 3 & Phase 4 BFF routes", async (_label, sess) => {
    state.session = sess
    const calls = [
      () => statusGet(),
      () => connectGet({ nextUrl: new URL("https://aura.example/api/calendar/connect") } as NextRequest),
      () => disconnectDelete(),
      () => getPrefsRoute(),
      () => resetLearnedRoute(),
      () => getPolicyRoute(),
      () => disablePolicyRoute(),
      () => getGoals(new Request("https://aura.example/api/calendar/goals")),
      () => getGoalById(new Request("https://aura.example"), { params: Promise.resolve({ goalId: "g1" }) }),
      () => markNotifReadRoute(new Request("https://aura.example", { method: "POST" }), { params: Promise.resolve({ notificationId: "n1" }) }),
      () => getGoalEvents(new Request("https://aura.example/api/calendar/goals/events")),
      () => directorySearchGet(new Request("https://aura.example/api/calendar/directory/search?q=abhi")),
      () => rulesGet(new Request("https://aura.example/api/calendar/availability/rules")),
      () => ruleDelete(new Request("https://aura.example"), { params: Promise.resolve({ ruleId: "r1" }) }),
      () => facultyAvailGet(new Request("https://aura.example"), { params: Promise.resolve({ facultyId: "FAC_AG1" }) }),
      () => commonSlotsPost(jsonRequest("https://aura.example", { participant_erp_ids: ["S1"] })),
      () => policiesGet(),
      () => bookingsGet(new Request("https://aura.example/api/calendar/bookings")),
      () => bookingGet(new Request("https://aura.example"), { params: Promise.resolve({ bookingId: "b1" }) }),
      () => bookingActionPost(jsonRequest("https://aura.example", { action: "confirm" }), { params: Promise.resolve({ bookingId: "b1" }) }),
      () => bookingAuditGet(new Request("https://aura.example"), { params: Promise.resolve({ bookingId: "b1" }) }),
      () => sharedEventsGet(new Request("https://aura.example/api/calendar/shared-events")),
      () => sharedEventPatch(jsonRequest("https://aura.example", { title: "Seminar" }, "PATCH"), { params: Promise.resolve({ eventId: "e1" }) }),
      () => sharedEventDelete(new Request("https://aura.example"), { params: Promise.resolve({ eventId: "e1" }) }),
      () => sharedEventRsvpPost(jsonRequest("https://aura.example", { status: "going" }), { params: Promise.resolve({ eventId: "e1" }) }),
      () => notifsGet(new Request("https://aura.example/api/calendar/notifications")),
      () => notifReadPost(new Request("https://aura.example", { method: "POST" }), { params: Promise.resolve({ notificationId: "n1" }) }),
      () => eventsSseGet(new Request("https://aura.example/api/calendar/events")),
    ]
    for (const invoke of calls) {
      expect((await invoke()).status).toBe(401)
    }
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it("handles /api/calendar/timetable/sync queuing, status phases, scope, and keep_events without leaking raw errors", async () => {
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(jsonResponse({ status: "queued", job_id: "job/1" }, 202))
      .mockResolvedValueOnce(jsonResponse({ status: "PENDING", created: 0, updated: 0, removed: 0, errors: [] }))
      .mockResolvedValueOnce(jsonResponse({ status: "RUNNING", created: 1, updated: 0, removed: 0, errors: [] }))
      .mockResolvedValueOnce(jsonResponse({ status: "COMPLETED", created: 3, updated: 2, removed: 1, errors: ["internal Calendar API details"] }))
      .mockResolvedValueOnce(jsonResponse({ status: "FAILED", created: 0, updated: 0, removed: 0, errors: ["internal stack trace"] }))
      .mockResolvedValueOnce(jsonResponse({ ok: true }))
      .mockResolvedValueOnce(jsonResponse({ ok: true }))

    const accepted = await syncPost()
    expect(accepted.status).toBe(202)
    expect(await accepted.json()).toEqual({ status: "queued", job_id: "job/1" })

    const pendingRes = await syncGet(new Request("https://aura.example/api/calendar/timetable/sync?job_id=job%2F1"))
    expect(await pendingRes.json()).toEqual({ state: "syncing", phase: "queued", created: 0, updated: 0, removed: 0, hasWarnings: false })
    expect(String(vi.mocked(global.fetch).mock.calls[1][0])).toMatch(/\/calendar\/timetable\/sync\/status\?job_id=job%2F1$/)
    expect((vi.mocked(global.fetch).mock.calls[1][1]?.headers as Record<string, string>)?.Authorization).toMatch(/^Bearer /)

    const runningRes = await syncGet(new Request("https://aura.example/api/calendar/timetable/sync?job_id=j1"))
    expect(await runningRes.json()).toEqual({ state: "syncing", phase: "running", created: 1, updated: 0, removed: 0, hasWarnings: false })

    const completedRes = await syncGet(new Request("https://aura.example/api/calendar/timetable/sync?job_id=j1"))
    expect(await completedRes.json()).toEqual({ state: "completed", created: 3, updated: 2, removed: 1, hasWarnings: true })

    const failedRes = await syncGet(new Request("https://aura.example/api/calendar/timetable/sync?job_id=j1"))
    const failedBody = await failedRes.json()
    expect(failedBody).toEqual({ state: "failed", created: 0, updated: 0, removed: 0, hasWarnings: true })
    expect(JSON.stringify(failedBody)).not.toContain("internal stack trace")

    expect((await syncPost(jsonRequest("https://aura.example", { scope: "subject", subject_code: "IT301" }))).status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toEqual({ scope: "subject", subject_code: "IT301" })

    expect((await syncDelete(new Request("https://aura.example/api/calendar/timetable/sync?keep_events=true", { method: "DELETE" }))).status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("?keep_events=true")
  })

  it("maps backend TimeoutError to HTTP 504 across calendar-proxy and custom BFF routes", async () => {
    state.session = makeUserSession("faculty", { erpId: "FAC1", email: "fac1@dau.ac.in" })
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {})
    vi.mocked(global.fetch).mockRejectedValue(new DOMException("Backend timed out", "TimeoutError"))

    expect((await policiesPut(jsonRequest("https://aura.example/api/calendar/policies", { buffer_minutes: 10 }, "PUT"))).status).toBe(504)
    expect((await timetableMeGet(new Request("https://aura.example/api/timetable/me"))).status).toBe(504)
    expect((await syncGet(new Request("https://aura.example/api/calendar/timetable/sync"))).status).toBe(504)
    expect(warnSpy).toHaveBeenCalled()
    warnSpy.mockRestore()
  })

  it.each([
    ["connect invalid scope", () => connectGet({ nextUrl: new URL("https://aura.example/api/calendar/connect?scope=admin") } as NextRequest)],
    ["bookingId path traversal", () => bookingGet(new Request("https://aura.example"), { params: Promise.resolve({ bookingId: "../etc" }) })],
    ["rules inverted time range", () => rulesPut(jsonRequest("https://aura.example", { rule_type: "recurring_office_hours", start_time: "16:00", end_time: "14:00" }, "PUT"))],
    ["booking reschedule missing fields", () => bookingActionPost(jsonRequest("https://aura.example", { action: "reschedule" }), { params: Promise.resolve({ bookingId: "b1" }) })],
    ["policy default_duration_minutes < 15", () => policiesPut(jsonRequest("https://aura.example", { default_duration_minutes: 10 }, "PUT"))],
    ["policy max_duration_minutes < 15", () => policiesPut(jsonRequest("https://aura.example", { max_duration_minutes: 10 }, "PUT"))],
    ["automation policy level out of range", () => putPolicyRoute(jsonRequest("https://aura.example", { automation_level: 9 }, "PUT"))],
    ["goal invalid action", () => goalActionRoute(jsonRequest("https://aura.example", { action: "drop_all" }), { params: Promise.resolve({ goalId: "g1" }) })],
    ["chat invalid calendarAction decision", () => chatPost(jsonRequest("https://aura.example/api/chat", { question: "go", calendarAction: { taskId: "t1", planRevision: 1, decision: "drop_table" } }))],
  ])("rejects invalid BFF payload with 400: %s", async (_label, invoke) => {
    expect((await invoke()).status).toBe(400)
  })

  it("forwards Phase 3 goals, preferences, automation policy, and SSE stream routes", async () => {
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input).includes("/calendar/goals/events")) {
        return new Response('event: goal_created\ndata: {"goal_id":"g1"}\n\n', { status: 200, headers: { "Content-Type": "text/event-stream" } })
      }
      return jsonResponse({ ok: true })
    })

    expect((await deletePrefsRoute()).status).toBe(200)
    expect((await putPrefsRoute(jsonRequest("https://aura.example", { avoid_late_night: true }, "PUT"))).status).toBe(200)
    expect((await createGoalRoute(jsonRequest("https://aura.example", { title: "Study ML", target_minutes: 300 }))).status).toBe(200)
    expect((await patchGoalRoute(jsonRequest("https://aura.example", { priority: 4 }, "PATCH"), { params: Promise.resolve({ goalId: "g1" }) })).status).toBe(200)
    expect((await goalActionRoute(jsonRequest("https://aura.example", { action: "approve", revision: 2 }), { params: Promise.resolve({ goalId: "g1" }) })).status).toBe(200)

    const gRes = await getGoals(new Request("https://aura.example/api/calendar/goals?status=ACTIVE&refresh=true"))
    expect(gRes.status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("/calendar/goals?status=ACTIVE&refresh=true")

    const sseRes = await getGoalEvents(new Request("https://aura.example/api/calendar/goals/events"))
    expect(sseRes.status).toBe(200)
    expect(sseRes.headers.get("Content-Type")).toContain("text/event-stream")
    expect(await sseRes.text()).toContain("event: goal_created")
  })

  it("forwards Phase 4 coordination schemas, JWT claims, signal, and participant normalization", async () => {
    state.session = makeUserSession("faculty", {
      email: "abhishek@dau.ac.in",
      erpId: "FAC_AG1",
      department: "ICT",
      fullName: "Prof. Abhishek Gupta",
      facultyInitials: "AG1",
    })
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input).endsWith("/calendar/events")) {
        return new Response('event: booking_proposed\ndata: {"booking_id":"b1"}\n\n', { status: 200, headers: { "Content-Type": "text/event-stream" } })
      }
      return jsonResponse({ ok: true, url: "https://accounts.google.com/o/oauth2/auth" })
    })

    expect((await bookingsGet(new Request("https://aura.example/api/calendar/bookings"))).status).toBe(200)
    expect(signInternalJwt).toHaveBeenCalledWith(expect.objectContaining({ facultyInitials: "AG1", email: "abhishek@dau.ac.in" }))

    const connRes = await connectGet({ nextUrl: new URL("https://aura.example/api/calendar/connect?return_to=/settings/calendar&scope=events") } as NextRequest)
    expect(connRes.status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("/calendar/connect?return_to=%2Fsettings%2Fcalendar&scope=events")

    const stRes = await statusGet(new Request("https://aura.example/api/calendar/status", { signal: new AbortController().signal }))
    expect(stRes.status).toBe(200)
    expect(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.signal).toBeDefined()

    expect((await directorySearchGet(new Request("https://aura.example/api/calendar/directory/search?q=abhi&role=faculty"))).status).toBe(200)
    expect((await rulesPut(jsonRequest("https://aura.example", { rule_type: "recurring_office_hours", day_of_week: 2, start_time: "14:00", end_time: "16:00" }, "PUT"))).status).toBe(200)

    expect((await policiesPut(jsonRequest("https://aura.example", {
      auto_confirm_office_hours: false,
      buffer_minutes: 15,
      min_duration_minutes: 5,
      working_days: ["mon", "wed", "fri"],
      slot_step_minutes: 15,
      default_duration_minutes: 15,
      require_faculty_approval: false,
      allowed_departments: ["ICT", "CS"],
    }, "PUT"))).status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toMatchObject({
      working_days: ["mon", "wed", "fri"],
      slot_step_minutes: 15,
      default_duration_minutes: 15,
      require_faculty_approval: false,
      allowed_departments: ["ICT", "CS"],
    })

    expect((await bookingsPost(jsonRequest("https://aura.example", {
      booking_type: "faculty_appointment",
      title: "BTP Sync",
      host_erp_id: "FAC_AG1",
      host_query: "Dr. Patel",
      start_at: "2026-12-16T14:00:00+05:30",
      timezone: "Asia/Kolkata",
      proposal_only: true,
      sync_to_google: false,
    }))).status).toBe(200)

    // Participant alias normalization & canonical pass-through on PATCH /bookings/[bookingId]
    expect((await bookingPatch(jsonRequest("https://aura.example", {
      revision: 2,
      location: "Room 214",
      add_participant_erp_ids: ["202401002"],
      remove_participant_erp_ids: ["202401003"],
    }, "PATCH"), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toEqual({
      revision: 2,
      location: "Room 214",
      add_participants: ["202401002"],
      remove_participants: ["202401003"],
    })

    expect((await bookingPatch(jsonRequest("https://aura.example", {
      revision: 3,
      add_participants: [{ erp_id: "202401004", required: false }],
      remove_participants: ["202401002"],
    }, "PATCH"), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toEqual({
      revision: 3,
      add_participants: [{ erp_id: "202401004", required: false }],
      remove_participants: ["202401002"],
    })

    expect((await bookingActionPost(jsonRequest("https://aura.example", { action: "confirm", revision: 1 }), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(200)
    expect((await bookingActionPost(jsonRequest("https://aura.example", {
      action: "reschedule",
      expected_revision: 3,
      new_start_at: "2026-12-21T15:00:00+05:30",
      notes: "Moved to afternoon",
      sync_to_google: true,
    }), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(200)

    expect((await sharedEventsPost(jsonRequest("https://aura.example", {
      title: "AI Seminar",
      category: "seminar",
      visibility: "cohort",
      target_year: 2,
      target_sem: 4,
      target_sec: "A",
      timezone: "Asia/Kolkata",
      start_at: "2026-12-18T15:00:00+05:30",
      end_at: "2026-12-18T16:00:00+05:30",
    }))).status).toBe(200)

    expect((await sharedEventsGet(new Request("https://aura.example/api/calendar/shared-events?visibility=department&category=seminar&from_date=2026-12-18&to_date=2026-12-20"))).status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("visibility=department&category=seminar&from_date=2026-12-18&to_date=2026-12-20")

    expect((await sharedEventPatch(jsonRequest("https://aura.example", { status: "scheduled" }, "PATCH"), { params: Promise.resolve({ eventId: "e1" }) })).status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toEqual({ status: "ACTIVE" })

    expect((await sharedEventPatch(jsonRequest("https://aura.example", {
      title: "Updated Lab Briefing",
      visibility_scope: "cohort",
      target_year: 3,
      target_sem: 5,
      target_sec: "A",
      timezone: "Asia/Kolkata",
    }, "PATCH"), { params: Promise.resolve({ eventId: "ev_1" }) })).status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toMatchObject({
      visibility_scope: "cohort",
      target_year: 3,
      target_sem: 5,
      target_sec: "A",
      timezone: "Asia/Kolkata",
    })

    expect((await commonSlotsPost(jsonRequest("https://aura.example", { participant_erp_ids: ["S1"], start_at: "2026-12-18T09:00:00Z", end_at: "2026-12-18T18:00:00Z", duration_minutes: 5, include_google_calendar: true }))).status).toBe(200)
    expect((await facultyAvailGet(new Request("https://aura.example/api/calendar/availability/faculty/FAC_AG1?duration_minutes=5"), { params: Promise.resolve({ facultyId: "FAC_AG1" }) })).status).toBe(200)
    expect((await sharedEventRsvpPost(jsonRequest("https://aura.example", { status: "going" }), { params: Promise.resolve({ eventId: "e1" }) })).status).toBe(200)
    expect((await eventsSseGet(new Request("https://aura.example/api/calendar/events"))).status).toBe(200)
  })

  it("keeps idle streams alive and reports an interrupted upstream without a false completion", async () => {
    vi.mocked(global.fetch).mockResolvedValueOnce(new Response(
      ': keep-alive\r\n\r\ndata: {"type":"text-delta","delta":"hello"}\r\n\r\n',
    ))
    const response = await chatPost(jsonRequest("https://aura.example/api/chat", { question: "Hello?" }))
    const body = await response.text()
    expect(body).toContain(": keep-alive")
    expect(body).toContain("hello")
    expect(body).toContain("STREAM_INTERRUPTED")
    expect(body).not.toContain("[DONE]")
  })

  it("finishes the stream at DONE without waiting for an upstream socket close", async () => {
    const cancel = vi.fn()
    const body = new ReadableStream({
      start(c) { c.enqueue(new TextEncoder().encode("data: [DONE]\n\n")) },
      cancel,
    })
    vi.mocked(global.fetch).mockResolvedValueOnce(new Response(body))
    const response = await chatPost(jsonRequest("https://aura.example/api/chat", { question: "Hello?" }))
    expect(await response.text()).toBe(": connected\n\ndata: [DONE]\n\n")
    expect(cancel).toHaveBeenCalled()
  })

  it("tells the page when the chat server is full, so it can keep the question queued", async () => {
    vi.mocked(global.fetch).mockImplementation(async () =>
      jsonResponse({ detail: "busy" }, 503, { "X-Aura-Shed-By": "backend", "Retry-After": "7" }),
    )
    const res = await chatPost(jsonRequest("https://aura.example/api/chat", { question: "Library hours?" }))
    expect(res.status).toBe(503)
    expect(res.headers.get("Retry-After")).toBe("7")
    expect(res.headers.get("X-Aura-Shed-By")).toBe("backend")
    expect(await res.json()).toEqual({ code: "ADMISSION_OVERLOADED" })
  })

  // The backend accepts the same ones: see test_a_button_of_a_booking_without_a_task_reaches_the_booking.
  it.each([["confirm", 200], ["cancel", 200], ["reschedule", 200], ["approve", 400], ["modify", 400]])(
    "answers a %s of a booking without a task with %i in /api/chat", async (decision, status) => {
      vi.mocked(global.fetch).mockImplementation(async () => sseResponse([{ type: "text-delta", delta: "Done." }]))
      const response = await chatPost(jsonRequest("https://aura.example/api/chat", {
        question: "Cancel calendar plan",
        calendarAction: { decision, bookingId: "b1", bookingRevision: 2 },
      }))
      expect(response.status).toBe(status)
    },
  )

  it("forwards calendarAction across confirm, approve, and booking-only reschedule in /api/chat", async () => {
    vi.mocked(global.fetch).mockImplementation(async () =>
      sseResponse([
        { type: "calendar-status", phase: "executing" },
        { type: "calendar-action", action: { ...SAMPLE_CALENDAR_PLAN, phase: "completed" } },
      ]),
    )

    const confirmRes = await chatPost(jsonRequest("https://aura.example/api/chat", {
      question: "Confirm calendar plan",
      threadId: "thr-1",
      calendarAction: { taskId: "task-123", planRevision: 1, decision: "confirm" },
    }))
    expect(confirmRes.status).toBe(200)
    const relayed = await confirmRes.text()
    expect(relayed).toContain('"type":"calendar-status"')
    expect(relayed).toContain('"type":"calendar_plan"')
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls[0][1]?.body)).calendarAction).toEqual({
      taskId: "task-123",
      planRevision: 1,
      decision: "confirm",
    })

    expect((await chatPost(jsonRequest("https://aura.example/api/chat", {
      question: "Approve calendar plan",
      calendarAction: { taskId: "t1", planRevision: 1, decision: "approve", goalId: "g1", goalRevision: null },
    }))).status).toBe(200)

    expect((await chatPost(jsonRequest("https://aura.example/api/chat", {
      question: "Reschedule booking",
      calendarAction: {
        planHash: "hash-abc",
        decision: "reschedule",
        bookingId: "bkg-1",
        bookingRevision: 2,
        startAt: "2026-12-17T15:00:00+05:30",
        endAt: "2026-12-17T15:30:00+05:30",
        reason: "Lab conflict",
      },
    }))).status).toBe(200)
  })

  it.each([
    ["calendar_plan", { id: "thr-1", title: "Plan", messages: [{ role: "assistant", content: "Ready", calendar_action: SAMPLE_CALENDAR_PLAN }] }],
    [
      "calendar_plan with nullish plan_items fields",
      {
        id: "thr-null",
        title: "Plan with nulls",
        messages: [{
          role: "assistant",
          content: "Ready",
          calendar_action: {
            ...SAMPLE_CALENDAR_PLAN,
            clarification: null,
            verification_summary: null,
            plan_items: [{ ...SAMPLE_CALENDAR_PLAN.plan_items![0], reason: null, status: null, html_link: null, error: null }],
          },
        }],
      },
    ],
    [
      "Phase 3 goal calendar_plan with nullish fields and recommendations",
      {
        id: "thr-p3",
        title: "Goal",
        messages: [{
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
        }],
      },
    ],
    [
      "omitted affected_dates & null citations[].title",
      {
        id: "thr-p3-nulls",
        title: "Omitted dates & null title",
        messages: [{
          role: "assistant",
          content: "See recommendations",
          calendar_action: {
            type: "calendar_plan",
            task_id: "t2",
            plan_revision: 1,
            recommendations: [{ finding_type: "gap", severity: "info", title: "Tip", description: "Open window" }],
          },
          citations: [{ file: "syllabus.md", title: null }],
        }],
      },
    ],
    [
      "booking_confirmation with availability_summary and alternatives",
      {
        id: "thr-p4",
        title: "Appointment",
        messages: [{
          role: "assistant",
          content: "Proposal ready",
          calendar_action: {
            type: "booking_confirmation",
            status: "RESCHEDULED",
            plan_hash: "hash-abc",
            booking_id: "bkg-1",
            booking_status: "RESCHEDULED",
            booking_revision: 1,
            faculty_name: "Prof. Gupta",
            location: null,
            meeting_link: null,
            participants: [{ erp_id: "FAC_AG1", name: "Prof. Gupta", rsvp_status: "pending", availability_state: null }],
            availability_summary: { total_participants: 2, available_count: 2, required_available: true, completeness: "complete", status_label: "2/2 free", privacy_note: null },
            alternatives: [{ slot_index: 0, date: "2026-12-16", start_time: "14:00", end_time: "14:30", duration_minutes: 30, label: "Best", available_count: 2, total_count: 2, required_available: true, rank_reasons: ["Office hours"], completeness: "complete", start_at: "2026-12-16T14:00:00Z", end_at: "2026-12-16T14:30:00Z" }],
          },
        }],
      },
    ],
    [
      "booking with 500-char reason",
      {
        id: "t-reason-500",
        title: "Reason 500",
        updatedAt: 1700000000000,
        messages: [{
          id: "m-reason-500",
          role: "assistant",
          content: "Rescheduled.",
          calendar_action: { type: "booking", status: "pending_confirmation", reason: "r".repeat(500) },
        }],
      },
    ],
  ])("accepts %s in /api/auth/history", async (_label, thread) => {
    const res = await historyPost(jsonRequest("https://aura.example/api/auth/history", { threads: [thread] }))
    expect(res.status).toBe(200)
  })

  it("preserves normalized and legacy booking participant keys in /api/auth/history", async () => {
    const res = await historyPost(jsonRequest("https://aura.example/api/auth/history", {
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
    }))
    expect(res.status).toBe(200)
    const savedArg = saveThreadsForUserMock.mock.calls.at(-1)?.[1] as unknown as Array<{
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
