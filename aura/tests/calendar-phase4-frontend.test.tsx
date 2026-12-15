import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

vi.mock("next-auth", () => ({ getServerSession: vi.fn() }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("@/lib/api/backend", () => ({ backendUrl: (p: string) => `http://backend${p}` }))
vi.mock("@/lib/auth/internal-jwt", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/auth/internal-jwt")>()
  const signInternalJwt = vi.fn<(...args: unknown[]) => string>(() => "signed-phase4-token")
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
  saveThreadsForUser: vi.fn(async () => ({ ok: true })),
  getThreadsForUser: vi.fn(async () => []),
}))
vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

import { getServerSession } from "next-auth"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { GET as statusGet } from "@/app/api/calendar/status/route"
import { GET as connectGet } from "@/app/api/calendar/connect/route"
import { DELETE as disconnectDelete } from "@/app/api/calendar/disconnect/route"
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
import { POST as chatPost } from "@/app/api/chat/route"
import { POST as historyPost } from "@/app/api/auth/history/route"
import CalendarSettingsPage from "@/app/settings/calendar/page"
import SettingsHubPage from "@/app/settings/page"
import { BookingConfirmationCard } from "@/components/features/chat-ui/BookingConfirmationCard"
import { CalendarPlanCard } from "@/components/features/chat-ui/CalendarPlanCard"
import { BookingsDashboardPanel } from "@/components/features/dashboard/BookingsDashboardPanel"
import { FacultyCalendarDashboard } from "@/components/features/dashboard/FacultyCalendarDashboard"
import { SharedEventsPanel } from "@/components/features/dashboard/SharedEventsPanel"
import { StudentAcademicDashboard } from "@/components/features/dashboard/StudentAcademicDashboard"
import { useAuraChat } from "@/hooks/use-aura-chat"
import type { AppointmentRecord, CalendarActionData } from "@/lib/chat-types"
import type { NextRequest } from "next/server"

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

function mockRoleSession(role: "student" | "faculty", email = "user@dau.ac.in") {
  vi.mocked(useSession).mockReturnValue({
    data: {
      user: {
        email,
        role,
        erpId: role === "faculty" ? "FAC_AG1" : "202401001",
        department: "ICT",
        fullName: role === "faculty" ? "Prof. Abhishek Gupta" : "Meet Virugama",
        facultyInitials: role === "faculty" ? "AG1" : undefined,
      },
      expires: "9999-12-31T23:59:59.999Z",
    },
    status: "authenticated",
    update: vi.fn(),
  })
}

const SAMPLE_BOOKING: AppointmentRecord = {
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

describe("Calendar Phase 4 frontend BFF, Zod, and coordination UI", () => {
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

  it("enforces guest/unauth 401s, ID/Zod guards, full JWT claims, and scope forwarding across legacy & Phase 4 BFF routes", async () => {
    for (const sess of [null, { user: { erpId: "GUEST_1", role: "guest" } }]) {
      vi.mocked(getServerSession).mockResolvedValue(sess as never)
      expect((await statusGet()).status).toBe(401)
      expect((await connectGet({ nextUrl: new URL("https://aura.example/api/calendar/connect") } as NextRequest)).status).toBe(401)
      expect((await disconnectDelete()).status).toBe(401)
      expect((await directorySearchGet(new Request("https://aura.example/api/calendar/directory/search?q=abhi"))).status).toBe(401)
      expect((await rulesGet(new Request("https://aura.example/api/calendar/availability/rules"))).status).toBe(401)
      expect((await ruleDelete(new Request("https://aura.example"), { params: Promise.resolve({ ruleId: "r1" }) })).status).toBe(401)
      expect((await facultyAvailGet(new Request("https://aura.example"), { params: Promise.resolve({ facultyId: "FAC_AG1" }) })).status).toBe(401)
      expect((await commonSlotsPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ participant_erp_ids: ["S1"] }) }))).status).toBe(401)
      expect((await policiesGet()).status).toBe(401)
      expect((await bookingsGet(new Request("https://aura.example/api/calendar/bookings"))).status).toBe(401)
      expect((await bookingGet(new Request("https://aura.example"), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(401)
      expect((await bookingActionPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ action: "confirm" }) }), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(401)
      expect((await bookingAuditGet(new Request("https://aura.example"), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(401)
      expect((await sharedEventsGet(new Request("https://aura.example/api/calendar/shared-events"))).status).toBe(401)
      expect((await sharedEventPatch(new Request("https://aura.example", { method: "PATCH", body: JSON.stringify({ title: "Seminar" }) }), { params: Promise.resolve({ eventId: "e1" }) })).status).toBe(401)
      expect((await sharedEventDelete(new Request("https://aura.example"), { params: Promise.resolve({ eventId: "e1" }) })).status).toBe(401)
      expect((await sharedEventRsvpPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ status: "going" }) }), { params: Promise.resolve({ eventId: "e1" }) })).status).toBe(401)
      expect((await notifsGet(new Request("https://aura.example/api/calendar/notifications"))).status).toBe(401)
      expect((await notifReadPost(new Request("https://aura.example", { method: "POST" }), { params: Promise.resolve({ notificationId: "n1" }) })).status).toBe(401)
      expect((await eventsSseGet(new Request("https://aura.example/api/calendar/events"))).status).toBe(401)
    }

    vi.mocked(getServerSession).mockResolvedValue({
      user: {
        email: "abhishek@dau.ac.in",
        erpId: "FAC_AG1",
        role: "faculty",
        department: "ICT",
        fullName: "Prof. Abhishek Gupta",
        facultyInitials: "AG1",
      },
    } as never)

    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input).endsWith("/calendar/events")) {
        return new Response('event: booking_proposed\ndata: {"booking_id":"b1"}\n\n', {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      }
      if (String(input).endsWith("/chat/stream")) {
        return new Response('data: {"type":"text-delta","delta":"Rescheduled"}\n\ndata: [DONE]\n\n', {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      }
      return jsonResponse({ ok: true, url: "https://accounts.google.com/o/oauth2/auth" })
    })

    // Validation boundary rejections (400)
    expect((await connectGet({ nextUrl: new URL("https://aura.example/api/calendar/connect?scope=admin") } as NextRequest)).status).toBe(400)
    expect((await bookingGet(new Request("https://aura.example"), { params: Promise.resolve({ bookingId: "../etc" }) })).status).toBe(400)
    expect((await rulesPut(new Request("https://aura.example", { method: "PUT", body: JSON.stringify({ rule_type: "recurring_office_hours", start_time: "16:00", end_time: "14:00" }) }))).status).toBe(400)
    expect((await bookingActionPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ action: "reschedule" }) }), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(400)
    expect((await policiesPut(new Request("https://aura.example", { method: "PUT", body: JSON.stringify({ default_duration_minutes: 10 }) }))).status).toBe(400)

    // Happy path forwarding + facultyInitials/email JWT check + scope=events
    expect((await bookingsGet(new Request("https://aura.example/api/calendar/bookings"))).status).toBe(200)
    expect(signInternalJwt).toHaveBeenCalledWith(expect.objectContaining({ facultyInitials: "AG1", email: "abhishek@dau.ac.in" }))

    const connRes = await connectGet({ nextUrl: new URL("https://aura.example/api/calendar/connect?return_to=/settings/calendar&scope=events") } as NextRequest)
    expect(connRes.status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("/calendar/connect?return_to=%2Fsettings%2Fcalendar&scope=events")

    expect((await directorySearchGet(new Request("https://aura.example/api/calendar/directory/search?q=abhi&role=faculty"))).status).toBe(200)
    expect((await rulesPut(new Request("https://aura.example", { method: "PUT", body: JSON.stringify({ rule_type: "recurring_office_hours", day_of_week: 2, start_time: "14:00", end_time: "16:00" }) }))).status).toBe(200)
    expect((await policiesPut(new Request("https://aura.example", { method: "PUT", body: JSON.stringify({ auto_confirm_office_hours: false, buffer_minutes: 15 }) }))).status).toBe(200)
    expect((await bookingsPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ booking_type: "faculty_appointment", title: "BTP Sync", host_erp_id: "FAC_AG1", start_at: "2026-12-16T14:00:00+05:30" }) }))).status).toBe(200)
    expect((await bookingPatch(new Request("https://aura.example", { method: "PATCH", body: JSON.stringify({ location: "Room 214" }) }), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(200)
    expect((await bookingActionPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ action: "confirm", revision: 1 }) }), { params: Promise.resolve({ bookingId: "b1" }) })).status).toBe(200)
    expect((await sharedEventsPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ title: "AI Seminar", category: "seminar", visibility: "department", start_at: "2026-12-18T15:00:00+05:30", end_at: "2026-12-18T16:00:00+05:30" }) }))).status).toBe(200)
    expect((await sharedEventsGet(new Request("https://aura.example/api/calendar/shared-events?visibility=department&category=seminar&from_date=2026-12-18&to_date=2026-12-20"))).status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[0])).toContain("visibility=department&category=seminar&from_date=2026-12-18&to_date=2026-12-20")
    expect((await sharedEventPatch(new Request("https://aura.example", { method: "PATCH", body: JSON.stringify({ status: "scheduled" }) }), { params: Promise.resolve({ eventId: "e1" }) })).status).toBe(200)
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls.at(-1)?.[1]?.body))).toEqual({ status: "ACTIVE" })
    expect((await commonSlotsPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ participant_erp_ids: ["S1"], start_at: "2026-12-18T09:00:00Z", end_at: "2026-12-18T18:00:00Z", duration_minutes: 5, include_google_calendar: true }) }))).status).toBe(200)
    expect((await facultyAvailGet(new Request("https://aura.example/api/calendar/availability/faculty/FAC_AG1?duration_minutes=5"), { params: Promise.resolve({ facultyId: "FAC_AG1" }) })).status).toBe(200)
    expect((await policiesPut(new Request("https://aura.example", { method: "PUT", body: JSON.stringify({ min_duration_minutes: 5 }) }))).status).toBe(200)
    expect((await sharedEventRsvpPost(new Request("https://aura.example", { method: "POST", body: JSON.stringify({ status: "going" }) }), { params: Promise.resolve({ eventId: "e1" }) })).status).toBe(200)
    expect((await eventsSseGet(new Request("https://aura.example/api/calendar/events"))).status).toBe(200)

    // Chat reschedule action (bookingId-only without taskId/planRevision, with planHash) + History Zod alignment
    const chatRes = await chatPost(new Request("https://aura.example/api/chat", {
      method: "POST",
      body: JSON.stringify({
        question: "Reschedule booking",
        calendarAction: { planHash: "hash-abc", decision: "reschedule", bookingId: "bkg-1", bookingRevision: 2, startAt: "2026-12-17T15:00:00+05:30", endAt: "2026-12-17T15:30:00+05:30", reason: "Lab conflict" },
      }),
    }))
    expect(chatRes.status).toBe(200)

    const histRes = await historyPost(new Request("https://aura.example/api/auth/history", {
      method: "POST",
      body: JSON.stringify({
        threads: [{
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
        }],
      }),
    }))
    expect(histRes.status).toBe(200)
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
        return jsonResponse({ results: [
          { erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta", role: "faculty", department: "ICT" },
          { erp_id: "202401002", full_name: "Aarav Patel", role: "student", department: "ICT" },
        ] })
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

    // Notification dismiss
    fireEvent.click(screen.getByRole("button", { name: "Dismiss New slot available" }))
    await waitFor(() => expect(requests.some((r) => r.url === "/api/calendar/notifications/n-b1/read")).toBe(true))

    // Appointment proposal flow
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

    // Group meeting scheduler flow — verify free/tentative only (no private titles)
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

    // Confirm, Audit Log (via backend `entries` + `id` shape) on BookingCardItem
    fireEvent.click(screen.getAllByRole("button", { name: "Confirm" })[0])
    await waitFor(() => expect(requests.some((r) => r.url.endsWith("/action") && r.body?.includes('"confirm"'))).toBe(true))
    fireEvent.click(screen.getAllByRole("button", { name: "Audit Log" })[0])
    await waitFor(() => expect(screen.getByText("proposed")).toBeInTheDocument())

    // Shared Events conflict + RSVP
    render(<SharedEventsPanel enabled={true} />)
    await waitFor(() => expect(screen.getByText("AI Club Workshop")).toBeInTheDocument())
    expect(screen.getByText("Overlaps IT302 Lab")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "going" }))
    await waitFor(() => expect(requests.some((r) => r.url === "/api/calendar/shared-events/ev-1/rsvp")).toBe(true))
  }, 15_000)

  it("unlocks Settings & /settings/calendar and FacultyCalendarDashboard for faculty without student timetable sync", async () => {
    mockRoleSession("faculty", "abhishek@dau.ac.in")
    const calls: string[] = []
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      calls.push(`${init?.method ?? "GET"} ${url}`)
      if (url === "/api/calendar/status") return jsonResponse({ available: true, linked: true, scope: "calendar.events", can_write_calendar: true, can_sync_timetable: false })
      if (url === "/api/calendar/goals") return jsonResponse({ goals: [], pending_approvals: [], recommendations: [], notifications: [], action_history: [] })
      if (url === "/api/calendar/availability/rules") {
        return jsonResponse({ rules: [{ rule_id: "r-1", rule_type: "recurring_office_hours", day_of_week: 2, day: "Wednesday", start_time: "14:00", end_time: "16:00", slot_duration_minutes: 30, location: "Room 214" }] })
      }
      if (url === "/api/calendar/policies") return jsonResponse({ default_duration_minutes: 30, buffer_minutes: 10, min_notice_minutes: 60, max_horizon_days: 14, cancellation_deadline_minutes: 60, auto_confirm_office_hours: false, working_hours_start: "09:00", working_hours_end: "18:00" })
      if (url === "/api/timetable/me") return jsonResponse({ cohort: { year: null, sem: null, sec: null }, timetable: [{ id: "t1", day_of_week: 0, day: "Monday", start_time: "09:00", end_time: "10:00", course_code: "IT302", course_name: "Operating Systems", session_type: "lecture", room: "CEP 101", is_custom: false }] })
      return jsonResponse({ ok: true })
    })

    const { unmount: u1 } = render(<SettingsHubPage />)
    expect(screen.getByText("Calendar, Office Hours & Booking Policy")).toBeInTheDocument()
    u1()

    const { unmount: u2 } = render(<CalendarSettingsPage />)
    await waitFor(() => expect(screen.getByText("Calendar Connected")).toBeInTheDocument())
    expect(screen.queryByRole("button", { name: /Sync Timetable Now/i })).toBeNull()
    expect(screen.getByText("calendar.events enabled")).toBeInTheDocument()
    expect(screen.getByRole("radio", { name: /Enable direct booking invites/i })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByText(/Wednesday · 14:00–16:00/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /Add Availability Window/i }))
    await waitFor(() => expect(calls.some((c) => c.includes("PUT /api/calendar/availability/rules"))).toBe(true))
    u2()

    const { unmount: u3 } = render(<FacultyCalendarDashboard userName="Abhishek Gupta" departmentName="ICT" onSelectPrompt={vi.fn()} />)
    await waitFor(() => expect(screen.getByText(/Operating Systems/)).toBeInTheDocument())
    expect(screen.getByRole("tab", { name: /Appointments & Requests/i })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: /Office Hours & Availability/i })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: /Campus Events/i })).toBeInTheDocument()
    u3()

    // Student dashboard exposes Appointments & Meetings and Campus Events tabs
    mockRoleSession("student")
    const { unmount: u4 } = render(<StudentAcademicDashboard userName="Meet" storageScope="s-p4" />)
    await waitFor(() => expect(calls.some((c) => c.includes("/api/calendar/goals"))).toBe(true))
    expect(screen.getByRole("tab", { name: /Appointments & Meetings/i })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: /Campus Events/i })).toBeInTheDocument()
    u4()
  })

  it("renders interactive BookingConfirmationCard, CalendarPlanCard availability_summary, and Phase 4 SSE statuses", async () => {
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

    // Confirmed booking without task_id still sends structured reschedule decision with startAt + endAt + planHash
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

    // Fallback to onPromptAction when onDecision is absent
    rerender(
      <BookingConfirmationCard
        action={{
          type: "booking",
          booking_id: "bkg-chat-3",
          booking_status: "confirmed",
          event_title: "Fallback Sync",
        }}
        onPromptAction={onPromptAction}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    expect(onPromptAction).toHaveBeenCalledWith("Cancel booking bkg-chat-3")

    // CalendarPlanCard with availability_summary + Approve/Reject + multi-participant alternative
    const planAction: CalendarActionData = {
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
    }
    const planDecision = vi.fn()
    render(<CalendarPlanCard action={planAction} onDecision={planDecision} />)
    expect(screen.getByText("3/3 participants free")).toBeInTheDocument()
    expect(screen.getByText("Private titles hidden")).toBeInTheDocument()
    expect(screen.getByText(/3\/3 free/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(planDecision).toHaveBeenCalledWith({ taskId: "t-group", planRevision: 1, decision: "approve" })

    // Phase 4 SSE hook dispatch + status labels
    mockRoleSession("student")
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
        return new Response(
          [
            JSON.stringify({ type: "calendar-status", phase: "finding_common_slots" }),
            JSON.stringify({ type: "calendar-status", phase: "booking_proposed" }),
            JSON.stringify({ type: "text-delta", delta: "Proposed." }),
            JSON.stringify({ type: "calendar-action", action: { type: "appointment_booking", booking_id: "bkg-sse-1", booking_status: "proposed" } }),
          ].map((x) => `data: ${x}\n\n`).join("") + "data: [DONE]\n\n",
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        )
      }
      return jsonResponse({}, 404)
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    await act(async () => {
      await result.current.handleSendMessage("Book meeting with Prof. Gupta")
    })
    expect(dispatched).toContain("aura:calendar-bookings-changed")
  })

  it("covers loading, empty, error, booking failure, reschedule form, and cancellation states", async () => {
    let resolveFetch!: (r: Response) => void
    const pendingBookings = new Promise<Response>((res) => { resolveFetch = res })
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input) === "/api/calendar/notifications?unread_only=true") {
        return jsonResponse({ notifications: [] })
      }
      return pendingBookings
    })
    const { unmount } = render(<BookingsDashboardPanel enabled={true} />)
    expect(screen.getByText(/Loading appointments/i)).toBeInTheDocument()
    await act(async () => {
      resolveFetch(jsonResponse({ bookings: [] }))
    })
    await waitFor(() => expect(screen.getByText(/No bookings match this filter/i)).toBeInTheDocument())
    unmount()

    // Error state on failed bookings fetch
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      if (String(input) === "/api/calendar/notifications?unread_only=true") {
        return jsonResponse({ notifications: [] })
      }
      return jsonResponse({ error: "Bookings service offline" }, 502)
    })
    const { unmount: uErr } = render(<BookingsDashboardPanel enabled={true} />)
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Bookings service offline"))
    uErr()

    // Reschedule form + Cancel + Failed chat card state
    const calls: string[] = []
    vi.mocked(global.fetch).mockImplementation(async (input, init) => {
      const url = String(input)
      calls.push(`${init?.method ?? "GET"} ${url}`)
      if (url === "/api/calendar/bookings") return jsonResponse({ bookings: [SAMPLE_BOOKING] })
      if (url === "/api/calendar/notifications?unread_only=true") return jsonResponse({ notifications: [] })
      if (url === "/api/calendar/bookings/bkg-1/action") return jsonResponse({ ok: true })
      return jsonResponse({}, 404)
    })

    render(<BookingsDashboardPanel enabled={true} />)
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

    render(<BookingConfirmationCard action={{ type: "booking", status: "failed", event_title: "Failed Booking" }} />)
    expect(screen.getByText("Calendar event could not be created")).toBeInTheDocument()
  })

  it("normalizes PATCH /bookings participant keys and accepts 500-char reason in history", async () => {
    vi.mocked(getServerSession).mockResolvedValue({
      user: { erpId: "202401001", email: "202401001@dau.ac.in", role: "student" },
    })
    const patchedBodies: Record<string, unknown>[] = []
    vi.mocked(global.fetch).mockImplementation(async (_url, init) => {
      if (init?.body) {
        patchedBodies.push(JSON.parse(String(init.body)) as Record<string, unknown>)
      }
      return jsonResponse({ booking_id: "bkg-1" })
    })

    const resAlias = await bookingPatch(
      new Request("http://localhost/api/calendar/bookings/bkg-1", {
        method: "PATCH",
        body: JSON.stringify({
          revision: 2,
          add_participant_erp_ids: ["202401002"],
          remove_participant_erp_ids: ["202401003"],
        }),
      }),
      { params: Promise.resolve({ bookingId: "bkg-1" }) },
    )
    expect(resAlias.status).toBe(200)
    expect(patchedBodies[0]).toEqual({
      revision: 2,
      add_participants: ["202401002"],
      remove_participants: ["202401003"],
    })

    const resCanonical = await bookingPatch(
      new Request("http://localhost/api/calendar/bookings/bkg-1", {
        method: "PATCH",
        body: JSON.stringify({
          revision: 3,
          add_participants: [{ erp_id: "202401004", required: false }],
          remove_participants: ["202401002"],
        }),
      }),
      { params: Promise.resolve({ bookingId: "bkg-1" }) },
    )
    expect(resCanonical.status).toBe(200)
    expect(patchedBodies[1]).toEqual({
      revision: 3,
      add_participants: [{ erp_id: "202401004", required: false }],
      remove_participants: ["202401002"],
    })

    const longReason = "r".repeat(500)
    const histRes = await historyPost(
      new Request("http://localhost/api/auth/history", {
        method: "POST",
        body: JSON.stringify({
          threads: [
            {
              id: "t-reason-500",
              title: "Reason 500",
              updatedAt: 1700000000000,
              messages: [
                {
                  id: "m-reason-500",
                  role: "assistant",
                  content: "Rescheduled.",
                  calendar_action: {
                    type: "booking",
                    status: "pending_confirmation",
                    reason: longReason,
                  },
                },
              ],
            },
          ],
        }),
      }),
    )
    expect(histRes.status).toBe(200)
  })
})
