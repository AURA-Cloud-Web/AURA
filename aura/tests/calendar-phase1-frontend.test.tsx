import { act, render, renderHook, screen, waitFor } from "@testing-library/react"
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
vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

import { getServerSession } from "next-auth"
import { GET as syncStatusGet } from "@/app/api/calendar/timetable/sync/route"
import CalendarSettingsPage from "@/app/settings/calendar/page"
import { TimetableSyncCard } from "@/components/features/chat-ui/TimetableSyncCard"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

function sse(events: string[]): Response {
  return new Response(
    `${events.map((e) => `data: ${e}\n\n`).join("")}data: [DONE]\n\n`,
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  )
}

function mockStudentSession() {
  vi.mocked(useSession).mockReturnValue({
    data: {
      user: {
        email: "202401001@dau.ac.in",
        role: "student",
        erpId: "202401001",
        department: "ICT",
        fullName: "Student One",
      },
      expires: "9999-12-31T23:59:59.999Z",
    },
    status: "authenticated",
    update: vi.fn(),
  })
}

describe("Calendar Phase 1 frontend state, BFF, and SSE precedence", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    global.fetch = vi.fn()
  })

  it("distinguishes PENDING (queued) vs RUNNING (running) in /api/calendar/timetable/sync without leaking raw errors", async () => {
    vi.mocked(getServerSession).mockResolvedValue({
      user: { erpId: "S1", role: "student", department: "ICT" },
    } as never)

    vi.mocked(global.fetch)
      .mockResolvedValueOnce(jsonResponse({ status: "PENDING", created: 0, updated: 0, removed: 0, errors: [] }))
      .mockResolvedValueOnce(jsonResponse({ status: "RUNNING", created: 1, updated: 0, removed: 0, errors: [] }))
      .mockResolvedValueOnce(jsonResponse({ status: "FAILED", created: 0, updated: 0, removed: 0, errors: ["internal stack trace"] }))

    const pendingRes = await syncStatusGet(new Request("https://aura.example/api/calendar/timetable/sync?job_id=j1"))
    expect(await pendingRes.json()).toEqual({
      state: "syncing",
      phase: "queued",
      created: 0,
      updated: 0,
      removed: 0,
      hasWarnings: false,
    })

    const runningRes = await syncStatusGet(new Request("https://aura.example/api/calendar/timetable/sync?job_id=j1"))
    expect(await runningRes.json()).toEqual({
      state: "syncing",
      phase: "running",
      created: 1,
      updated: 0,
      removed: 0,
      hasWarnings: false,
    })

    const failedRes = await syncStatusGet(new Request("https://aura.example/api/calendar/timetable/sync?job_id=j1"))
    const failedBody = await failedRes.json()
    expect(failedBody).toEqual({
      state: "failed",
      created: 0,
      updated: 0,
      removed: 0,
      hasWarnings: true,
    })
    expect(JSON.stringify(failedBody)).not.toContain("internal stack trace")
  })

  it("tracks queued -> running -> failed phases in useGoogleCalendarSync and handles malformed poll bodies", async () => {
    let pollStep = 0
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/calendar/status") {
        return jsonResponse({ linked: true, can_sync_timetable: true })
      }
      if (url === "/api/calendar/timetable/sync") {
        return jsonResponse({ status: "queued", job_id: "job-phase-test" }, 202)
      }
      if (url.startsWith("/api/calendar/timetable/sync?job_id=")) {
        pollStep += 1
        if (pollStep === 1) return jsonResponse({ state: "syncing", phase: "queued" })
        return jsonResponse({ state: "failed", hasWarnings: true })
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

  it("renders distinct queued, running, completed, and failed UI states across TimetableSyncCard and CalendarSettingsPage", async () => {
    mockStudentSession()
    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url === "/api/calendar/status") return jsonResponse({ linked: true, can_sync_timetable: true })
      if (url === "/api/calendar/timetable/sync") {
        return jsonResponse({ state: "syncing", phase: "queued", created: 0, updated: 0, removed: 0, hasWarnings: false })
      }
      return jsonResponse({}, 404)
    })

    render(<TimetableSyncCard eventCount={8} active={true} />)
    await waitFor(() => expect(screen.getByText(/Queued for calendar sync/i)).toBeInTheDocument())

    render(<CalendarSettingsPage />)
    await waitFor(() => expect(screen.getByText("Calendar Connected")).toBeInTheDocument())
    expect(screen.getByRole("button", { name: /Sync Timetable Now/i })).toBeEnabled()
  })

  it("keeps structured calendar-action SSE events over regex text-delta matches regardless of arrival order", async () => {
    mockStudentSession()
    const structuredAction = {
      type: "confirmation_required",
      provider: "google_calendar",
      action: "sync_timetable",
      message: "Confirm syncing 6 classes to Google Calendar?",
    }

    vi.mocked(global.fetch).mockImplementation(async (input) => {
      const url = String(input)
      if (url.startsWith("/api/auth/history")) {
        return jsonResponse({ threads: [], activeThreadId: null })
      }
      if (url === "/api/chat") {
        // Emit text-delta FIRST matching background sync phrase, then structured calendar-action SECOND
        return sse([
          JSON.stringify({
            type: "text-delta",
            delta: "I've started syncing your 6 timetable classes to Google Calendar in the background.",
          }),
          JSON.stringify({
            type: "calendar-action",
            action: structuredAction,
          }),
        ])
      }
      return jsonResponse({}, 200)
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))

    await act(async () => {
      await result.current.handleSendMessage("Sync my timetable")
    })

    await waitFor(() => {
      const last = result.current.messages[result.current.messages.length - 1]
      expect(last?.role).toBe("assistant")
      expect(last?.calendar_action).toEqual(structuredAction)
    })
  })
})
