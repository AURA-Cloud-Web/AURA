import { describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"
import TimetablePage from "../app/dashboard/timetable/page"
import { CampusTimetable } from "../app/dashboard/timetable/campus-timetable"
import sessions from "../app/dashboard/timetable/winter.json"
import { WorkspaceShell } from "../components/ui/workspace-shell"

const auth = vi.hoisted(() => ({ role: "" }))
vi.mock("next-auth", () => ({ getServerSession: async () => auth.role ? { user: { role: auth.role } } : null }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("next/navigation", () => ({ redirect: (target: string) => { throw new Error("redirect " + target) } }))

describe("Winter campus schedule", () => {
  it("links from dashboards independently of personal timetable setup", () => {
    render(<WorkspaceShell title="Dashboard" section="dashboard">Welcome</WorkspaceShell>)
    expect(screen.getByRole("link", { name: /winter 2026/i })).toHaveAttribute("href", "/dashboard/timetable")
  })

  it.each(["student", "faculty", "dean", "registrar", "admin"])("serves %s without a profile lookup", async role => {
    auth.role = role
    const page = await TimetablePage()
    expect(page.props.children.props.sessions).toHaveLength(443)
  })

  it.each([["", "/login"], ["guest", "/"]])("preserves the dashboard restriction for %s", async (role, path) => {
    auth.role = role
    await expect(TimetablePage()).rejects.toThrow("redirect " + path)
  })

  it("retains all cohort assignments and ignores headers, stray marks and free slots", () => {
    expect(sessions.flatMap(s => s.cohorts)).toHaveLength(483)
    expect(sessions.filter(s => s.kind === "Lecture")).toHaveLength(339)
    expect(sessions.filter(s => s.kind === "Tutorial")).toHaveLength(29)
    expect(sessions.filter(s => s.kind === "Lab")).toHaveLength(75)
    expect(sessions.every(s => s.day >= 0 && s.day < 5 && s.start < s.end)).toBe(true)
    expect(sessions.find(s => s.course === "IC107 (B)" && s.day === 0)).toMatchObject({
      start: "08:00", end: "08:50", room: "CEP-106", detail: "Slot-1 (M1)",
    })
    expect(sessions.some(s => s.start === "14:00" && s.end === "14:50")).toBe(true)
    expect(sessions.some(s => s.day === 2 && s.start >= "16:00" && s.kind === "Lecture")).toBe(false)
    expect(sessions.filter(s => s.course === "IT559" && s.kind === "Lab")).toEqual([
      expect.objectContaining({ day: 3, start: "17:00", end: "19:00", cohorts: expect.arrayContaining(["MTech (ICT) Sem-II"]) }),
    ])
  })

  it("filters by day, programme, type, course and group and can reset an empty search", () => {
    render(<CampusTimetable sessions={sessions.filter(s => s.course.startsWith("IC111"))} />)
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
