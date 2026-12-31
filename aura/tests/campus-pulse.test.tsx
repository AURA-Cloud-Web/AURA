import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/pulse",
  useSearchParams: () => new URLSearchParams(),
}))
const proxied = vi.hoisted(() => vi.fn())
vi.mock("@/lib/api/calendar-proxy", async (original) => ({ ...(await original<object>()), proxyCalendarRequest: proxied }))

import { DELETE, GET, POST } from "@/app/api/pulse/[[...path]]/route"
import { PulseReportsPanel } from "@/components/features/dashboard/PulseReportsPanel"
import { CampusPulse } from "@/components/features/pulse/CampusPulse"
import { PulseWriter } from "@/components/features/pulse/PulseWriter"
import { jsonResponse, mockSessionValue, stubDomEnvironment } from "./helpers/test-utils"

type Call = { url: string; method: string; body?: Record<string, unknown> }
const calls: Call[] = []

function backend(answers: Record<string, (call: Call) => Response>) {
  vi.mocked(global.fetch).mockImplementation(async (input, init) => {
    const call = { url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined }
    calls.push(call)
    const key = Object.keys(answers).find((one) => `${call.method} ${call.url}`.startsWith(one))
    return key ? answers[key](call) : jsonResponse({})
  })
}

const course = { id: "course:XX101", category: "course", code: "XX101", title: "Test Course" }
const issue = {
  id: 7, place: "Wing B", kind: "water", location: "Second floor", summary: "The cooler gives warm water.",
  confirmations: 2, resolved_votes: 0, created_at: "2026-12-28T10:00:00+05:30", i_confirmed: false, i_resolved: false,
}
const board = {
  min_reviews: 3,
  professor: [
    { id: "professor:one", category: "professor", code: null, title: "First Teacher", dish: null, n: 5, rating: 4.2 },
    { id: "professor:two", category: "professor", code: null, title: "Second Teacher", dish: null, n: 1, rating: null },
  ],
  course: [], food: [{ id: "food:n", category: "food", code: null, title: "Night canteen", dish: "masala dosa", n: 3, rating: 4 }],
  issues: [issue],
}
const DRAFT = "0f0e0d0c-0b0a-4a0b-8c0d-0e0f0a0b0c0d"

beforeEach(() => {
  vi.clearAllMocks()
  calls.length = 0
  global.fetch = vi.fn()
  stubDomEnvironment()
  mockSessionValue(useSession, "student")
})
afterEach(() => vi.unstubAllGlobals())

describe("campus pulse page", () => {
  it("shows a rating only when there are enough reviews", async () => {
    backend({ "GET /api/pulse": () => jsonResponse(board) })
    render(<CampusPulse />)
    expect(await screen.findByText("First Teacher")).toBeInTheDocument()
    expect(within(screen.getByRole("list", { name: "Highest rated" })).getByText("4.2")).toBeInTheDocument()
    const waiting = screen.getByRole("list", { name: "Waiting for more reviews" })
    expect(waiting).toHaveTextContent("Second Teacher")
    expect(waiting).toHaveTextContent("1 review, 2 more needed")

    fireEvent.click(screen.getByText("Food today"))
    expect(screen.getByRole("list", { name: "Highest rated" })).toHaveTextContent("Masala dosaNight canteen")
    fireEvent.click(screen.getByText("Courses"))
    expect(screen.getByText("No course reviews yet")).toBeInTheDocument()
  })

  it("reports an entry with a reason", async () => {
    backend({
      "POST /api/pulse/reports": () => jsonResponse({ message: "Thanks." }),
      "GET /api/pulse": () => jsonResponse(board),
    })
    render(<CampusPulse />)
    fireEvent.click(await screen.findByRole("button", { name: "Report" }))
    fireEvent.click(screen.getByRole("button", { name: "It is rude or hateful" }))
    expect(await screen.findByText("Thanks. An admin will look at it.")).toBeInTheDocument()
    expect(calls.find((call) => call.method === "POST")?.body).toEqual({ kind: "issue", id: 7, reason: "rude" })
  })

  it("lets an admin hide what students reported", async () => {
    const entry = { kind: "review", id: 4, subject: "Test Course", body: "Not nice at all.", hidden: false, checked: false, reports: 1, reasons: ["rude"] }
    backend({
      "POST /api/admin/pulse/review/4/hide": () => jsonResponse({ entries: [{ ...entry, hidden: true, checked: true }] }),
      "GET /api/admin/pulse": () => jsonResponse({ entries: [entry] }),
    })
    render(<PulseReportsPanel />)
    expect(await screen.findByText("1 report: rude or hateful")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Hide" }))
    expect(await screen.findByText("Hidden")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Keep hidden" })).not.toBeInTheDocument()
  })

  it("adds one voice to a hostel problem", async () => {
    backend({
      "POST /api/pulse/issues/7/votes": () => jsonResponse({ issues: [{ ...issue, confirmations: 3, i_confirmed: true }] }),
      "GET /api/pulse": () => jsonResponse(board),
    })
    render(<CampusPulse />)
    expect(await screen.findByText("2 students have this problem.")).toBeInTheDocument()
    fireEvent.click(screen.getByText("I have this too"))
    expect(await screen.findByText("3 students have this problem.")).toBeInTheDocument()
    expect(screen.getByText("You reported this").closest("button")).toBeDisabled()
    expect(calls.find((call) => call.method === "POST")?.body).toEqual({ vote: "confirm" })
  })

  it("opens a search result with its reviews", async () => {
    backend({
      "GET /api/pulse/subjects": () => jsonResponse({ subjects: [course] }),
      "GET /api/pulse/subject?": () => jsonResponse({
        ...course, dish: null, n: 1, rating: null, details: {}, reviews: [{ id: 1, rating: 5, body: "Useful labs.", dish: null, month: "2026-11" }],
      }),
      "GET /api/pulse": () => jsonResponse(board),
    })
    render(<CampusPulse />)
    fireEvent.change(await screen.findByLabelText("Find a professor, course or food place"), { target: { value: "xx101" } })
    fireEvent.click(await screen.findByText("Test Course"))
    expect(await screen.findByText("Useful labs.")).toBeInTheDocument()
    expect(screen.getByText("1 review so far. The average shows once there are 3.")).toBeInTheDocument()
    expect(within(screen.getByRole("dialog")).getByText("Write a review").closest("a")).toHaveAttribute("href", "/pulse/write?id=course%3AXX101")
  })

  it("says when it is switched off, and offers a retry when it only failed", async () => {
    backend({ "GET /api/pulse": () => jsonResponse({ error: "Off" }, 404) })
    const { unmount } = render(<CampusPulse />)
    expect(await screen.findByText("Campus Pulse is switched off right now")).toBeInTheDocument()
    unmount()
    let tries = 0
    backend({ "GET /api/pulse": () => (tries++ ? jsonResponse(board) : jsonResponse({ error: "Campus Pulse didn't load. Please try again." }, 502)) })
    render(<CampusPulse />)
    fireEvent.click(await screen.findByText("Retry"))
    expect(await screen.findByText("First Teacher")).toBeInTheDocument()
  })
})

const says = (text: string | RegExp) => waitFor(() => expect(screen.getByLabelText("Conversation")).toHaveTextContent(text))
const tap = async (label: string) => fireEvent.click(await screen.findByText(label, { selector: "button" }))
const type = async (text: string) => {
  const box = () => screen.getByLabelText<HTMLInputElement>("Your answer")
  await waitFor(() => expect(box().placeholder).not.toBe(""))
  fireEvent.change(box(), { target: { value: text } })
  fireEvent.submit(box())
}

describe("writing on campus pulse", { timeout: 15_000 }, () => {
  const drafted = (call: Call) => jsonResponse({ id: DRAFT, body: "The labs were useful.", rating: call.body?.rating ?? null, dish: null, location: null })

  it("shows what others will read and posts only after a yes", async () => {
    backend({
      "GET /api/pulse/subject?": () => jsonResponse({ ...course, reviews: [] }),
      "POST /api/pulse/drafts/": () => jsonResponse({ message: "Published anonymously." }),
      "POST /api/pulse/drafts": drafted,
    })
    render(<PulseWriter id="course:XX101" />)
    await says("Let's review XX101, Test Course.")
    await type("4/5")
    await type("short")
    await says("at least 10 letters")
    await type("Labs were really useful")
    await says(/Your name is not on it.*4 out of 5.*The labs were useful\./)
    expect(calls.filter((call) => call.method === "POST").map((call) => call.url)).toEqual(["/api/pulse/drafts"])
    expect(calls.at(-1)?.body).toMatchObject({ subject: "course:XX101", text: "Labs were really useful", rating: 4 })
    await tap("Post it")
    await says("Posted without your name.")
    expect(calls.at(-1)?.url).toBe(`/api/pulse/drafts/${DRAFT}/publish`)
  })

  it("reports a hostel problem, and a no deletes the draft", async () => {
    backend({
      "GET /api/pulse/subjects": () => jsonResponse({ subjects: [{ id: "hostel:wing-b", category: "hostel", code: null, title: "Wing B" }] }),
      "POST /api/pulse/drafts": drafted,
    })
    render(<PulseWriter about="hostel" />)
    await tap("Wing B")
    await type("pani")
    await type("Second floor")
    await type("The cooler gives warm water")
    await says("Water, Wing B, Second floor")
    expect(calls.at(-1)?.body).toMatchObject({ subject: "hostel:wing-b", issue_type: "water", location: "Second floor" })
    await tap("No, leave it")
    await says("Okay, nothing was posted.")
    expect(calls.at(-1)).toMatchObject({ method: "DELETE", url: `/api/pulse/drafts/${DRAFT}` })
  })

  it("explains a refused text and lets the student change it", async () => {
    let tries = 0
    backend({
      "GET /api/pulse/subject?": () => jsonResponse({ ...course, reviews: [] }),
      "POST /api/pulse/drafts": (call) => (tries++ ? drafted(call) : jsonResponse({ error: "Please leave out names." }, 422)),
    })
    render(<PulseWriter id="course:XX101" />)
    await tap("4, good")
    await type("Someone was rude to me")
    await says("Please leave out names.")
    await tap("Change the text")
    await type("Labs were really useful")
    await says("4 out of 5")
  })
})

describe("campus pulse proxy", () => {
  const at = (path: string) => ({ params: Promise.resolve({ path: path ? path.split("/") : undefined }) })
  const url = "http://x/api/pulse"

  it("passes on only the addresses it knows", async () => {
    proxied.mockResolvedValue(jsonResponse({}))
    await GET(new Request(`${url}/subjects?q=a`), at("subjects"))
    expect(proxied).toHaveBeenLastCalledWith("GET", "/pulse/subjects?q=a", expect.anything())
    await POST(new Request(url, { method: "POST", body: JSON.stringify({ vote: "confirm" }) }), at("issues/7/votes"))
    expect(proxied).toHaveBeenLastCalledWith("POST", "/pulse/issues/7/votes", expect.objectContaining({ body: { vote: "confirm" } }))
    await DELETE(new Request(url, { method: "DELETE" }), at(`drafts/${DRAFT}`))
    expect(proxied).toHaveBeenCalledTimes(3)
    for (const path of ["../admin/features", "issues/7", "drafts/x/publish", "issues/7/votes/.."]) {
      expect((await POST(new Request(url, { method: "POST", body: "{}" }), at(path))).status).toBe(404)
    }
    expect(proxied).toHaveBeenCalledTimes(3)
  })
})
