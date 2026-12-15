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
import { CalendarPlanCard } from "@/components/features/chat-ui/CalendarPlanCard"
import { MessageList } from "@/components/features/chat-ui/MessageList"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { DocumentViewerProvider } from "@/hooks/use-document-viewer"
import type { CalendarActionData, CalendarPlanPhase } from "@/lib/chat-types"

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
}

function sse(events: string[]): Response {
  return new Response(`${events.map((e) => `data: ${e}\n\n`).join("")}data: [DONE]\n\n`, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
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

const SAMPLE_PLAN: CalendarActionData = {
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

describe("Calendar Phase 2 frontend states, plan preview, BFF & OAuth guard", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    global.fetch = vi.fn()
    Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: vi.fn() })
  })

  it.each([
    ["planning", "Planning…"],
    ["retrieving_context", "Retrieving calendar context…"],
    ["checking_conflicts", "Checking conflicts…"],
    ["executing", "Executing…"],
    ["verifying", "Verifying…"],
  ])("maps live calendar-status SSE phase %s to %s and keeps StreamingIndicator visible", async (phase, expected) => {
    mockStudentSession()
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

    const { container } = render(
      <DocumentViewerProvider>
        <MessageList
          messages={result.current.messages}
          loading={result.current.loading}
          thinkingStep={result.current.thinkingStep}
          activeCitations={[]}
          onRegenerate={vi.fn()}
          onCalendarSyncConfirm={vi.fn()}
        />
      </DocumentViewerProvider>,
    )
    expect(container.textContent).toContain(expected)
    await act(async () => {
      resolveDone(jsonResponse({}))
      await sendPromise
    })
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
          ...SAMPLE_PLAN,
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
    const { rerender } = render(<CalendarPlanCard action={SAMPLE_PLAN} onDecision={onDecision} />)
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

    rerender(<CalendarPlanCard action={{ ...SAMPLE_PLAN, plan_revision: 2 }} onDecision={onDecision} />)
    fireEvent.click(screen.getByRole("button", { name: "Modify" }))
    fireEvent.change(screen.getByLabelText("Describe plan changes"), { target: { value: "Move to Friday" } })
    fireEvent.click(screen.getByRole("button", { name: "Apply changes" }))
    expect(onDecision).toHaveBeenLastCalledWith({ taskId: "task-123", planRevision: 2, decision: "modify", note: "Move to Friday" })

    rerender(<CalendarPlanCard action={{ ...SAMPLE_PLAN, plan_revision: 3 }} onDecision={onDecision} />)
    fireEvent.click(screen.getByRole("button", { name: /2026-12-14/ }))
    expect(onDecision).toHaveBeenLastCalledWith({ taskId: "task-123", planRevision: 3, decision: "alternatives", slotIndex: 0 })

    rerender(<CalendarPlanCard action={{ ...SAMPLE_PLAN, plan_revision: 4 }} onDecision={onDecision} />)
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    expect(onDecision).toHaveBeenLastCalledWith({ taskId: "task-123", planRevision: 4, decision: "cancel" })
  })

  it("forwards calendarAction in /api/chat and accepts calendar_plan in /api/auth/history", async () => {
    vi.mocked(getServerSession).mockResolvedValue({ user: { email: "s1@dau.ac.in", erpId: "S1", role: "student" } } as never)
    vi.mocked(global.fetch).mockResolvedValueOnce(sse([
      JSON.stringify({ type: "calendar-status", phase: "executing" }),
      JSON.stringify({ type: "calendar-action", action: { ...SAMPLE_PLAN, phase: "completed" } }),
    ]))

    const badChat = await chatPost(new Request("https://aura.example/api/chat", {
      method: "POST",
      body: JSON.stringify({ question: "go", calendarAction: { taskId: "t1", planRevision: 1, decision: "drop_table" } }),
    }))
    expect(badChat.status).toBe(400)

    const chatRes = await chatPost(new Request("https://aura.example/api/chat", {
      method: "POST",
      body: JSON.stringify({
        question: "Confirm calendar plan",
        threadId: "thr-1",
        calendarAction: { taskId: "task-123", planRevision: 1, decision: "confirm" },
      }),
    }))
    expect(chatRes.status).toBe(200)
    const relayed = await chatRes.text()
    expect(relayed).toContain('"type":"calendar-status"')
    expect(relayed).toContain('"type":"calendar_plan"')
    expect(JSON.parse(String(vi.mocked(global.fetch).mock.calls[0][1]?.body)).calendarAction).toEqual({
      taskId: "task-123", planRevision: 1, decision: "confirm",
    })

    const histRes = await historyPost(new Request("https://aura.example/api/auth/history", {
      method: "POST",
      body: JSON.stringify({
        threads: [{ id: "thr-1", title: "Plan", messages: [{ role: "assistant", content: "Ready", calendar_action: SAMPLE_PLAN }] }],
      }),
    }))
    expect(histRes.status).toBe(200)

    const nullablePlanRes = await historyPost(new Request("https://aura.example/api/auth/history", {
      method: "POST",
      body: JSON.stringify({
        threads: [{
          id: "thr-null",
          title: "Plan with nulls",
          messages: [{
            role: "assistant",
            content: "Ready",
            calendar_action: {
              ...SAMPLE_PLAN,
              clarification: null,
              verification_summary: null,
              plan_items: [{
                ...SAMPLE_PLAN.plan_items![0],
                reason: null,
                status: null,
                html_link: null,
                error: null,
              }],
            },
          }],
        }],
      }),
    }))
    expect(nullablePlanRes.status).toBe(200)
  })

  it("skips automatic timetable sync after OAuth return when connect reason is calendar_plan", async () => {
    vi.resetModules()
    const { useGoogleCalendarSync } = await import("@/hooks/use-google-calendar-sync")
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

    const { result } = renderHook(() => useGoogleCalendarSync({ enabled: true }))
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
})
