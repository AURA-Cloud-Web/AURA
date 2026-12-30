import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/book",
  useSearchParams: () => new URLSearchParams(),
}))

import { BookingAssistant } from "@/components/features/booking-chat/BookingAssistant"
import { matchChoice } from "@/hooks/use-guided-chat"
import { addDays, campusToday, nextWeekdays } from "@/lib/booking-chat/days"
import { topicOf } from "@/lib/booking-chat/script"
import { jsonResponse, mockSessionValue, stubDomEnvironment } from "./helpers/test-utils"

type Answer = (url: string, init?: RequestInit) => Response | Promise<Response>
const calls: { url: string; method: string; body?: Record<string, unknown> }[] = []

function backend(answers: Record<string, Answer>) {
  vi.mocked(global.fetch).mockImplementation(async (input, init) => {
    const url = String(input)
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined })
    const key = Object.keys(answers).find((path) => url.startsWith(path))
    return key ? answers[key](url, init) : jsonResponse({})
  })
}

const posts = (path: string) => calls.filter((call) => call.method === "POST" && call.url.startsWith(path))
// By text, because looking up a role reads the style of every element, which is slow in a long conversation.
const tap = async (label: string | RegExp) => fireEvent.click(await screen.findByText(label, { selector: "button" }))
const type = async (text: string) => {
  const box = () => screen.getByLabelText<HTMLInputElement>("Your answer")
  await waitFor(() => expect(box().placeholder).not.toBe(""))
  fireEvent.change(box(), { target: { value: text } })
  fireEvent.submit(box())
}
const says = (text: string | RegExp) => waitFor(() => expect(screen.getByLabelText("Conversation")).toHaveTextContent(text))

const professor = { erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta", role: "faculty", department: "ICT" }
const day = nextWeekdays(5, addDays(campusToday(), 1))[0]
const slot = (time: string, end: string) => ({
  date: day, start_time: time, end_time: end, start_at: `${day}T${time}:00+05:30`, end_at: `${day}T${end}:00+05:30`,
  duration_minutes: 30, location: "FB 2101",
})
const booking = (over = {}) => ({
  booking_id: "b1", booking_type: "faculty_appointment", title: "BTP review", status: "pending_confirmation", revision: 3,
  organizer_erp_id: "202401001", host_erp_id: "FAC_AG1", ...slot("10:00", "10:30"),
  participants: [{ erp_id: "202401001", full_name: "Student One" }, { erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta" }],
  ...over,
})
const student = { erpId: "202401001", isFaculty: false }

// Whole conversations, so a busy machine can need more than the usual five seconds.
describe("booking assistant", { timeout: 15_000 }, () => {
  beforeEach(() => {
    vi.clearAllMocks()
    calls.length = 0
    global.fetch = vi.fn()
    stubDomEnvironment()
    mockSessionValue(useSession, "student")
  })
  afterEach(() => vi.unstubAllGlobals())

  const appointmentBackend = (create: Answer) => backend({
    "/api/calendar/directory/search": () => jsonResponse({ results: [professor] }),
    "/api/calendar/availability/faculty/FAC_AG1": () => jsonResponse({
      completeness: "partial", warnings: ["Calendar not linked."], slots: [slot("11:00", "11:30"), slot("10:00", "10:30")],
    }),
    "/api/calendar/bookings": create,
  })

  async function reachSummary() {
    await tap("Meet a professor")
    await type("Abhishek")
    await tap(/Prof\. Abhishek Gupta/)
    await type("30")
    await tap("Suggest a time")
    await tap(/10:00 – 10:30/)
    await type("BTP review")
    await type("skip")
    await says(/Please check this before I send it.*With: Prof\. Abhishek Gupta.*About: BTP review.*Where: FB 2101/)
  }

  it("books an appointment only after the person says yes", async () => {
    appointmentBackend(() => jsonResponse(booking(), 201))
    render(<BookingAssistant {...student} />)
    await reachSummary()
    expect(posts("/api/calendar/bookings")).toHaveLength(0)
    await type("haan")
    await says(/Request sent to Prof\. Abhishek Gupta.*once they confirm/)
    expect(posts("/api/calendar/bookings").map((call) => call.body)).toEqual([expect.objectContaining({
      booking_type: "faculty_appointment", title: "BTP review", host_erp_id: "FAC_AG1", participant_erp_ids: ["FAC_AG1"],
      start_at: `${day}T10:00:00+05:30`, end_at: `${day}T10:30:00+05:30`, duration_minutes: 30, location: "FB 2101",
      idempotency_key: expect.any(String),
    })])
    expect(posts("/api/calendar/bookings")[0].body).not.toHaveProperty("description")
    expect(screen.getByRole("link", { name: /See my bookings/ })).toHaveAttribute("href", "/dashboard?tab=appointments")
    expect(screen.getByLabelText("Conversation")).toHaveTextContent("Note: Calendar not linked.")
    await says("Anything else?")
  })

  it("keeps the details when the time was just taken, and books another", async () => {
    let tries = 0
    appointmentBackend(() => (tries++ ? jsonResponse(booking(), 201) : jsonResponse({ error: "That slot was just booked." }, 409)))
    render(<BookingAssistant {...student} />)
    await reachSummary()
    await tap("Yes, send request")
    await says(/That slot was just booked\. *AURA: That was not saved/)
    await tap("Pick another time")
    await tap("Suggest a time")
    await tap(/11:00 – 11:30/)
    await tap("Yes, send request")
    await says(/Request sent/)
    expect(posts("/api/calendar/bookings")[1].body).toMatchObject({ title: "BTP review", start_at: `${day}T11:00:00+05:30` })
  })

  it("saves nothing on no", async () => {
    appointmentBackend(() => jsonResponse(booking(), 201))
    render(<BookingAssistant {...student} />)
    await reachSummary()
    await type("no")
    await says("I haven't booked anything")
    expect(posts("/api/calendar/bookings")).toHaveLength(0)
  })

  it("saves nothing after going back to the menu", async () => {
    appointmentBackend(() => jsonResponse(booking(), 201))
    render(<BookingAssistant {...student} />)
    await reachSummary()
    await type("start over")
    await tap("Something else")
    await says("The AI assistant can answer other questions.")
    expect(posts("/api/calendar/bookings")).toHaveLength(0)
  })

  it("does not let an answer that arrives late carry on after leaving it", async () => {
    let arrive: (res: Response) => void = () => {}
    backend({ "/api/calendar/bookings": () => new Promise<Response>((resolve) => { arrive = resolve }) })
    const { rerender } = render(<BookingAssistant {...student} topic="bookings" />)
    await screen.findByText(/Finding your bookings/)
    expect(screen.getByRole("button", { name: "Start over" })).toBeDisabled()
    rerender(<BookingAssistant {...student} topic="goal" />)
    await says("What do you want to study or finish?")
    await act(async () => arrive(jsonResponse({ bookings: [booking()] })))
    expect(screen.getByLabelText("Conversation")).not.toHaveTextContent("Which one?")
  })

  it("cancels a booking with its reason and version", async () => {
    backend({ "/api/calendar/bookings": (_url, init) => jsonResponse(init?.method === "POST" ? booking({ status: "cancelled" }) : { bookings: [booking(), booking({ booking_id: "b0", title: "Old", status: "cancelled" })] }) })
    render(<BookingAssistant {...student} />)
    await type("cancel my appointment")
    await tap(/BTP review/)
    expect(screen.queryByRole("button", { name: /^Old/ })).toBeNull()
    await says("Waiting for confirmation")
    // The professor confirms it, not the student who asked.
    expect(screen.queryByRole("button", { name: "Confirm it" })).toBeNull()
    await tap("Cancel it")
    await type("Exam that day")
    await type("no dont cancel")
    await says("I didn't get that")
    expect(posts("/api/calendar/bookings")).toHaveLength(0)
    await tap("Yes, cancel it")
    await says('"BTP review" is cancelled.')
    expect(posts("/api/calendar/bookings/b1/action").map((call) => call.body)).toEqual([{ action: "cancel", revision: 3, reason: "Exam that day" }])
  })

  it("lets a professor confirm a request, and offers them only what they can do", async () => {
    backend({ "/api/calendar/bookings": (_url, init) => jsonResponse(init?.method === "POST" ? booking({ status: "confirmed" }) : { bookings: [booking()] }) })
    render(<BookingAssistant erpId="FAC_AG1" isFaculty />)
    await screen.findByRole("button", { name: "Requests and bookings" })
    expect(within(screen.getByRole("group", { name: "Options" })).getAllByRole("button").map((one) => one.textContent)).toEqual([
      "Requests and bookings", "Set up a group meeting", "Reply to a campus event", "Something else",
    ])
    await tap("Requests and bookings")
    await tap(/BTP review/)
    await tap("Confirm it")
    await tap("Yes, confirm it")
    await says('"BTP review" is confirmed')
    expect(posts("/api/calendar/bookings/b1/action")[0].body).toEqual({ action: "confirm", revision: 3 })
  })

  it("moves a booking to a free time of the professor", async () => {
    backend({
      "/api/calendar/availability/faculty/FAC_AG1": () => jsonResponse({ completeness: "complete", warnings: [], slots: [slot("15:00", "15:30")] }),
      "/api/calendar/bookings": (_url, init) => jsonResponse(init?.method === "POST" ? booking({ status: "rescheduled" }) : { bookings: [booking()] }),
    })
    render(<BookingAssistant {...student} topic="bookings" />)
    await tap(/BTP review/)
    await tap("Change the time")
    await tap("Suggest a time")
    await tap(/15:00 – 15:30/)
    await tap("Yes, move it")
    await says(/"BTP review" is moved to/)
    expect(posts("/api/calendar/bookings/b1/action")[0].body).toEqual({
      action: "reschedule", revision: 3, start_at: `${day}T15:00:00+05:30`, end_at: `${day}T15:30:00+05:30`, duration_minutes: 30,
    })
  })

  it("sets up a group meeting with a classmate's ID", async () => {
    backend({
      "/api/calendar/directory/search": () => jsonResponse({ results: [] }),
      "/api/calendar/availability/common-slots": () => jsonResponse({ candidates: [{ ...slot("16:00", "16:45"), duration_minutes: 45, available_count: 2, total_count: 2 }] }),
      "/api/calendar/bookings": () => jsonResponse(booking({ booking_type: "group_meeting" }), 201),
    })
    render(<BookingAssistant {...student} topic="group" />)
    await type("202401001")
    await says("You are already included.")
    await type("202401002")
    await type("no")
    await tap("45 min")
    await tap("Suggest a time")
    expect(await screen.findByText("2 of 2 free")).toBeInTheDocument()
    await tap(/16:00 – 16:45/)
    await type("Project sync")
    await tap("Decide later")
    await tap("Yes, set it up")
    await says("To make it final, open your bookings here and confirm it.")
    expect(posts("/api/calendar/availability/common-slots")[0].body).toMatchObject({ participant_erp_ids: ["202401002"], duration_minutes: 45 })
    expect(posts("/api/calendar/bookings")[0].body).toMatchObject({ booking_type: "group_meeting", participant_erp_ids: ["202401002"], title: "Project sync" })
  })

  it("saves a study goal from typed amounts", async () => {
    backend({ "/api/calendar/goals": () => jsonResponse({ goal_id: "g1" }, 201) })
    render(<BookingAssistant {...student} topic="goal" />)
    await type("Finish DBMS")
    await type("900")
    await says("Please type a number of hours from 1 to 200.")
    await type("6 hours")
    await tap("45 min")
    await tap("No deadline")
    await tap("Yes, save it")
    await says("Your goal is saved.")
    expect(posts("/api/calendar/goals")[0].body).toEqual({
      title: "Finish DBMS", target_minutes: 360, preferred_session_minutes: 45, priority: 3, automation_level: 0,
    })
  })

  it("replies to a campus event", async () => {
    backend({ "/api/calendar/shared-events": (_url, init) => jsonResponse(init?.method === "POST" ? {} : { events: [
      { event_id: "e1", title: "AI Seminar", category: "seminar", visibility: "university", start_at: `${day}T16:00:00+05:30`, end_at: `${day}T17:00:00+05:30`, has_conflict: true },
    ] }) })
    render(<BookingAssistant {...student} topic="events" />)
    await tap(/AI Seminar/)
    await says("This overlaps with something on your timetable")
    await tap("Going")
    await says("Your reply to AI Seminar: Going.")
    expect(posts("/api/calendar/shared-events/e1/rsvp")[0].body).toEqual({ status: "going", sync_to_calendar: true })
  })

  it("explains a lost connection in plain words", async () => {
    backend({ "/api/calendar/bookings": () => { throw new TypeError("Failed to fetch") } })
    render(<BookingAssistant {...student} topic="bookings" />)
    await says("I couldn't reach AURA. Check your connection and try again.")
    await says("Anything else?")
  })

  it("reads typed words without guessing", () => {
    const choices = [{ label: "Yes, cancel it", value: 1 }, { label: "No, leave it", value: 2, words: "nahi dont" }]
    expect(matchChoice(choices, "Yes")?.value).toBe(1)
    expect(matchChoice(choices, "nahi")?.value).toBe(2)
    expect(matchChoice(choices, "don't cancel")).toBeUndefined()
    expect(matchChoice(choices, "it")).toBeUndefined()
    expect(["cancel my group meeting", "meet with friends", "I want to meet Prof. Gupta", "any workshops?", "hostel fees"].map(topicOf))
      .toEqual(["bookings", "group", "appointment", "events", undefined])
  })

  it("skips weekends and month ends", () => {
    expect(nextWeekdays(3, "2027-01-01")).toEqual(["2027-01-01", "2027-01-04", "2027-01-05"])
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01")
  })
})
