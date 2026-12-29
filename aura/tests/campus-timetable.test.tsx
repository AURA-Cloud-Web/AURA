import { afterEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"
import TimetablePage from "../app/dashboard/timetable/page"
import { CampusTimetable } from "../app/dashboard/timetable/campus-timetable"

import { WorkspaceShell } from "../components/ui/workspace-shell"

const sessions = [
  { day: 0, start: "08:00", end: "08:50", kind: "Lecture", detail: "A", room: "LT-01",
    faculty: "Instructor", course: "IC111", cohorts: ["BTech Sem-II"] },
  { day: 3, start: "11:00", end: "12:00", kind: "Tutorial", detail: "T5", room: "CEP-106",
    faculty: "Instructor", course: "IC111", cohorts: ["BTech Sem-II"] },
]

afterEach(() => vi.unstubAllGlobals())
vi.mock("@/lib/auth/internal-jwt", () => ({ signSessionInternalJwt: () => "test-token" }))
const auth = vi.hoisted(() => ({ role: "" }))
vi.mock("next-auth", () => ({ getServerSession: async () => auth.role ? { user: { role: auth.role } } : null }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("next/navigation", () => ({ redirect: (target: string) => { throw new Error("redirect " + target) } }))

describe("Winter campus schedule", () => {
  it("links from dashboards independently of personal timetable setup", () => {
    render(<WorkspaceShell title="Dashboard" section="dashboard">Welcome</WorkspaceShell>)
    expect(screen.getByRole("link", { name: /winter 2026/i })).toHaveAttribute("href", "/dashboard/timetable")
  })

  it.each(["student", "faculty", "admin"])("serves %s without a profile lookup", async role => {
    auth.role = role
    const fetcher = vi.fn().mockResolvedValue(Response.json({ sessions, notes: [] }))
    vi.stubGlobal("fetch", fetcher)
    const page = await TimetablePage()
    expect(fetcher).toHaveBeenCalledWith(expect.stringMatching(/\/timetable\/campus$/), expect.objectContaining({
      headers: { Authorization: "Bearer test-token" }, cache: "no-store",
    }))
    expect(page.props.children.props.sessions).toEqual(sessions)
  })

  it.each([["", "/login"], ["guest", "/"]])("preserves the dashboard restriction for %s", async (role, path) => {
    auth.role = role
    await expect(TimetablePage()).rejects.toThrow("redirect " + path)
  })

  it("reports an unavailable workbook without exposing backend errors", async () => {
    auth.role = "student"
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("private path", { status: 503 })))
    render(await TimetablePage())
    expect(screen.getByRole("alert")).toHaveTextContent("temporarily unavailable")
    expect(screen.queryByText("private path")).toBeNull()
  })

  it("filters by day, programme, type, course and group and can reset an empty search", () => {
    render(<CampusTimetable sessions={sessions} notes={[]} />)
    fireEvent.change(screen.getByLabelText("Programme"), { target: { value: "BTech" } })
    fireEvent.change(screen.getByLabelText("Session type"), { target: { value: "Tutorial" } })
    fireEvent.change(screen.getByLabelText("Weekday"), { target: { value: "Thursday" } })
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "ic111 T5 cep106" } })
    expect(screen.getByRole("status")).toHaveTextContent("1 session")
    expect(screen.getByText("11:00 – 12:00")).toBeVisible()
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "missing" } })
    expect(screen.getByText(/No scheduled classes/)).toBeVisible()
    fireEvent.click(screen.getByText("Clear filters"))
    expect(screen.getByRole("heading", { name: "Monday" })).toBeVisible()
  })
})
