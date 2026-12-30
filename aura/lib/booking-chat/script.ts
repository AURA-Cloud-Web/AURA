import type { Choice, Talk } from "@/hooks/use-guided-chat"
import type { AppointmentRecord, DirectoryParticipant, SharedEventRecord, SharedEventRSVPStatus } from "@/lib/chat-types"
import {
  changeCalendarBooking,
  createCalendarBooking,
  fetchFacultyAvailabilitySlots,
  findCommonMeetingSlots,
  readApiErrorMessage,
} from "@/lib/api/calendar-bookings-client"
import { idempotencyHeader, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import { addDays, campusToday, dayLabel } from "./days"
import { attempt, confirmStep, NO, pickDate, pickPerson, pickSlot, save, whenOf, type LoadSlots, type Me } from "./steps"

export const TOPICS = ["appointment", "group", "bookings", "goal", "events"] as const
export type Topic = (typeof TOPICS)[number]

const SKIP = { label: "Skip", value: "", words: `${NO} none nothing` }
const SEE_BOOKINGS = { href: "/dashboard?tab=appointments", label: "See my bookings" }

async function getJson<T>(url: string, fallback: string): Promise<T> {
  const res = await fetch(url, { cache: "no-store" })
  if (!res.ok) throw new Error(await readApiErrorMessage(res, fallback))
  return (await res.json()) as T
}

async function postJson(url: string, body: unknown, fallback: string): Promise<true> {
  const key = idempotencyKey(url, body)
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...idempotencyHeader(key) },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw new Error(await readApiErrorMessage(res, fallback))
  settleIdempotencyKey(key)
  return true
}

const minutes = (options: number[]): Choice<number>[] =>
  options.map((value) => ({ label: `${value} min`, value, words: "minutes minute mins" }))

const topicCheck = (text: string) =>
  text.length < 2 ? "Please give it a short title." : text.length > 200 ? "Please keep it under 200 characters." : undefined

const facultySlots = (id: string, duration: number): LoadSlots => (from, to) =>
  fetchFacultyAvailabilitySlots(id, { start_date: from, end_date: to, duration_minutes: duration })

const sharedSlots = (ids: string[], duration: number): LoadSlots => async (from, to) => {
  const found = await findCommonMeetingSlots({
    participant_erp_ids: ids, start_date: from, end_date: to, duration_minutes: duration, preferred_period: "any", limit: 20,
  })
  return {
    warnings: found.warnings,
    slots: found.candidates.map((slot) => ({ ...slot, detail: `${slot.available_count} of ${slot.total_count} free` })),
  }
}

async function bookAppointment(talk: Talk) {
  const person = await pickPerson(talk, "Who would you like to meet?", "faculty")
  const duration = await talk.choose("How long do you need?", minutes([15, 20, 30, 45, 60]))
  let slot = await pickSlot(talk, facultySlots(person.erp_id, duration))
  if (!slot) return
  const title = await talk.ask("What is it about?", {
    placeholder: "e.g. BTP milestone review",
    choices: ["Project discussion", "Doubt clearing", "Course advice"].map((value) => ({ label: value, value })),
    check: topicCheck,
  })
  const note = await talk.ask(`Anything ${person.full_name} should know first?`, {
    placeholder: "Add a note…",
    choices: [SKIP],
    check: (text) => (text.length > 2000 ? "Please keep the note under 2,000 characters." : undefined),
  })
  while (slot) {
    const chosen = slot
    const place = chosen.location ? `\nWhere: ${chosen.location}` : ""
    const sure = await confirmStep(
      talk,
      `Please check this before I send it:\n\nWith: ${person.full_name}\nWhen: ${whenOf(chosen)}\nAbout: ${title}${place}${note ? `\nNote: ${note}` : ""}`,
      "Yes, send request",
      "Change the time",
    )
    if (sure === "no") return void talk.say("Okay, I haven't booked anything.")
    const made = sure === "change" ? "change" : await save(talk, () => createCalendarBooking({
      booking_type: "faculty_appointment",
      title,
      description: note || undefined,
      host_erp_id: person.erp_id,
      participant_erp_ids: [person.erp_id],
      start_at: chosen.start_at,
      end_at: chosen.end_at,
      duration_minutes: chosen.duration_minutes,
      location: chosen.location || undefined,
    }), "Pick another time")
    if (made === undefined) return
    if (made !== "change") {
      return void talk.say(made.status.toLowerCase() === "confirmed"
        ? `Booked with ${person.full_name} for ${whenOf(chosen)}.`
        : `Request sent to ${person.full_name} for ${whenOf(chosen)}. It is booked once they confirm.`, SEE_BOOKINGS)
    }
    slot = await pickSlot(talk, facultySlots(person.erp_id, duration))
  }
}

async function bookGroup(talk: Talk, me: Me) {
  const people: DirectoryParticipant[] = []
  let question = me.isFaculty
    ? "Who should join? Type a name or a student ID."
    : "Who should join? Type a professor's name, or a classmate's 9-digit student ID."
  for (;;) {
    const person = await pickPerson(talk, question, "all")
    if (person.erp_id === me.erpId) talk.say("You are already included.")
    else if (people.some((one) => one.erp_id === person.erp_id)) talk.say(`${person.full_name} is already on the list.`)
    else people.push(person)
    question = "Who else should join?"
    if (!people.length) continue
    if (people.length >= 29) break
    const more = await talk.choose(`Joining you: ${people.map((one) => one.full_name).join(", ")}. Anyone else?`, [
      { label: "No, find a time", value: false, words: "no nahi done" },
      { label: "Yes, add someone", value: true, words: "yes haan another" },
    ])
    if (!more) break
  }
  const duration = await talk.choose("How long is the meeting?", minutes([30, 45, 60, 90]))
  const ids = people.map((one) => one.erp_id)
  let slot = await pickSlot(talk, sharedSlots(ids, duration))
  if (!slot) return
  const title = await talk.ask("What is the meeting about?", { placeholder: "e.g. Project sync", check: topicCheck })
  const place = await talk.ask("Where will you meet?", {
    placeholder: "Room or link…",
    choices: [{ label: "Decide later", value: "" }, { label: "Online", value: "Online" }],
    check: (text) => (text.length > 256 ? "Please keep it under 256 characters." : undefined),
  })
  while (slot) {
    const chosen = slot
    const sure = await confirmStep(
      talk,
      `Please check this before I save it:\n\nWith: ${people.map((one) => one.full_name).join(", ")}\nWhen: ${whenOf(chosen)}\nAbout: ${title}${place ? `\nWhere: ${place}` : ""}`,
      "Yes, set it up",
      "Change the time",
    )
    if (sure === "no") return void talk.say("Okay, I haven't set anything up.")
    const made = sure === "change" ? "change" : await save(talk, () => createCalendarBooking({
      booking_type: "group_meeting",
      title,
      participant_erp_ids: ids,
      start_at: chosen.start_at,
      end_at: chosen.end_at,
      duration_minutes: chosen.duration_minutes,
      location: place || undefined,
    }), "Pick another time")
    if (made === undefined) return
    if (made !== "change") {
      return void talk.say(made.status.toLowerCase() === "confirmed"
        ? `Your meeting is set for ${whenOf(chosen)}.`
        : `Your meeting is saved for ${whenOf(chosen)}. To make it final, open your bookings here and confirm it.`, SEE_BOOKINGS)
    }
    slot = await pickSlot(talk, sharedSlots(ids, duration))
  }
}

const OPEN = ["proposed", "pending_confirmation", "confirmed", "rescheduled"]
const statusOf = (booking: AppointmentRecord) => booking.status.toLowerCase()
const bookingWhen = (booking: AppointmentRecord) => whenOf({
  date: booking.date ?? booking.start_at.slice(0, 10),
  start_time: booking.start_time ?? booking.start_at.slice(11, 16),
  end_time: booking.end_time ?? booking.end_at.slice(11, 16),
})

const statusText = (booking: AppointmentRecord) => {
  const waiting = ["proposed", "pending_confirmation"].includes(statusOf(booking))
  return waiting ? "Waiting for confirmation" : statusOf(booking) === "rescheduled" ? "Rescheduled" : "Confirmed"
}

async function manageBookings(talk: Talk, me: Me) {
  const loaded = await attempt(talk, getJson<{ bookings?: AppointmentRecord[] }>(
    `/api/calendar/bookings?from_date=${campusToday()}&limit=50`, "Failed to load your bookings.",
  ), "Finding your bookings…")
  if (!loaded) return
  const open = (loaded.bookings ?? []).filter((one) => OPEN.includes(statusOf(one)) && Date.parse(one.end_at) > Date.now())
  if (!open.length) return void talk.say("You have no upcoming bookings.")
  const booking = await talk.choose<AppointmentRecord | null>("Which one?", [
    ...open.slice(0, 10).map((one) => ({ label: one.title, value: one, detail: bookingWhen(one) })),
    { label: "None of these", value: null },
  ])
  if (!booking) {
    if (open.length > 10) talk.say("The rest are on your dashboard.", SEE_BOOKINGS)
    return
  }

  const others = booking.participants.filter((one) => one.erp_id !== me.erpId)
  const names = others.map((one) => one.full_name ?? one.erp_id).join(", ")
  const details = `${booking.title}\n${bookingWhen(booking)}\n${statusText(booking)}${names ? `\nWith: ${names}` : ""}${booking.location ? `\nWhere: ${booking.location}` : ""}`
  if (booking.organizer_erp_id !== me.erpId && booking.host_erp_id !== me.erpId) {
    return void talk.say(`${details}\n\nOnly the person who set it up can change it.`)
  }
  // A professor confirms an appointment with them. Without one, whoever set the meeting up does.
  const mayConfirm = (booking.host_erp_id ?? booking.organizer_erp_id) === me.erpId
    && ["proposed", "pending_confirmation"].includes(statusOf(booking))
  const action = await talk.choose<"confirm" | "reschedule" | "cancel" | "back">(`${details}\n\nWhat would you like to do?`, [
    ...(mayConfirm ? [{ label: "Confirm it", value: "confirm" as const }] : []),
    { label: "Change the time", value: "reschedule", words: "reschedule shift postpone" },
    { label: "Cancel it", value: "cancel" },
    { label: "Nothing", value: "back", words: "no nahi back" },
  ])
  if (action === "back") return

  if (action === "confirm") {
    if (await confirmStep(talk, `Confirm "${booking.title}" on ${bookingWhen(booking)}?`, "Yes, confirm it") !== "yes") {
      return void talk.say("Okay, I left it as it was.")
    }
    const done = await save(talk, () => changeCalendarBooking(booking.booking_id, "confirm", { revision: booking.revision }))
    if (done) talk.say(`"${booking.title}" is confirmed for ${bookingWhen(booking)}.`, SEE_BOOKINGS)
    return
  }

  if (action === "cancel") {
    const reason = await talk.ask("Would you like to give a reason?", {
      placeholder: "Type a reason…",
      choices: [SKIP],
      check: (text) => (text.length > 500 ? "Please keep it under 500 characters." : undefined),
    })
    if (await confirmStep(talk, `Cancel "${booking.title}" on ${bookingWhen(booking)}? This can't be undone.`, "Yes, cancel it") !== "yes") {
      return void talk.say("Okay, I left it as it was.")
    }
    const done = await save(talk, () => changeCalendarBooking(booking.booking_id, "cancel", { revision: booking.revision, reason: reason || undefined }))
    if (done) talk.say(`"${booking.title}" is cancelled.`, SEE_BOOKINGS)
    return
  }

  const load = booking.host_erp_id && booking.host_erp_id !== me.erpId
    ? facultySlots(booking.host_erp_id, booking.duration_minutes)
    : sharedSlots(others.length ? others.map((one) => one.erp_id) : [me.erpId], booking.duration_minutes)
  for (;;) {
    const slot = await pickSlot(talk, load)
    if (!slot) return
    const sure = await confirmStep(talk, `Move "${booking.title}" from ${bookingWhen(booking)} to ${whenOf(slot)}?`, "Yes, move it", "Pick another time")
    if (sure === "no") return void talk.say("Okay, I left it as it was.")
    const moved = sure === "change" ? "change" : await save(talk, () => changeCalendarBooking(booking.booking_id, "reschedule", {
      revision: booking.revision, start_at: slot.start_at, end_at: slot.end_at, duration_minutes: slot.duration_minutes,
    }), "Pick another time")
    if (moved === undefined) return
    if (moved !== "change") return void talk.say(`"${booking.title}" is moved to ${whenOf(slot)}.`, SEE_BOOKINGS)
  }
}

const inRange = (low: number, high: number, what: string) => (text: string) => {
  const number = parseFloat(text)
  return number >= low && number <= high ? undefined : `Please type a number of ${what} from ${low} to ${high}.`
}

async function setGoal(talk: Talk) {
  const title = await talk.ask("What do you want to study or finish?", {
    placeholder: "e.g. Finish the DBMS syllabus",
    check: (text) => (text.length < 3 ? "Please use at least 3 letters." : topicCheck(text)),
  })
  const hours = parseFloat(await talk.ask("How many hours in total?", {
    placeholder: "Hours…",
    choices: ["3", "6", "10", "20"].map((value) => ({ label: `${value} hours`, value })),
    check: inRange(1, 200, "hours"),
  }))
  const session = parseFloat(await talk.ask("How long should one study session be?", {
    placeholder: "Minutes…",
    choices: ["30", "45", "60", "90"].map((value) => ({ label: `${value} min`, value })),
    check: inRange(15, 240, "minutes"),
  }))
  const today = campusToday()
  let deadline = await talk.choose("When should it be done?", [
    { label: "In one week", value: addDays(today, 7), detail: dayLabel(addDays(today, 7)) },
    { label: "In two weeks", value: addDays(today, 14), detail: dayLabel(addDays(today, 14)) },
    { label: "In a month", value: addDays(today, 30), detail: dayLabel(addDays(today, 30)) },
    { label: "Another date", value: "date" },
    { label: "No deadline", value: "", words: "no none" },
  ])
  if (deadline === "date") deadline = await pickDate(talk, "Pick the date.", 365)
  const by = deadline ? `\nBy: ${dayLabel(deadline)}` : ""
  if (await confirmStep(talk, `Please check your goal:\n\n${title}\n${hours} hours, ${session} minutes at a time${by}`, "Yes, save it") !== "yes") {
    return void talk.say("Okay, I haven't saved a goal.")
  }
  const done = await save(talk, () => postJson("/api/calendar/goals", {
    title,
    target_minutes: Math.round(hours * 60),
    preferred_session_minutes: Math.round(session),
    deadline_at: deadline ? new Date(`${deadline}T23:59:00+05:30`).toISOString() : undefined,
    priority: 3,
    automation_level: 0,
  }, "Failed to save the goal."))
  if (done) {
    talk.say("Your goal is saved. AURA will only suggest study times for it.", { href: "/dashboard?tab=goals", label: "See my goals" })
  }
}

async function answerEvent(talk: Talk) {
  const loaded = await attempt(talk, getJson<{ events?: SharedEventRecord[] }>(
    `/api/calendar/shared-events?from_date=${campusToday()}&limit=100`, "Failed to load campus events.",
  ), "Finding events…")
  if (!loaded) return
  const events = (loaded.events ?? []).filter((one) => one.status?.toLowerCase() !== "cancelled")
  if (!events.length) return void talk.say("There are no upcoming campus events right now.")
  const eventWhen = (one: SharedEventRecord) => whenOf({
    date: one.date ?? one.start_at.slice(0, 10),
    start_time: one.start_time ?? one.start_at.slice(11, 16),
    end_time: one.end_time ?? one.end_at.slice(11, 16),
  })
  const more = { href: "/dashboard?tab=events", label: "See campus events" }
  const event = await talk.choose<SharedEventRecord | null>("Which event?", [
    ...events.slice(0, 10).map((one) => ({ label: one.title, value: one, detail: eventWhen(one) })),
    { label: "None of these", value: null },
  ])
  if (!event) {
    if (events.length > 10) talk.say("The rest are on your dashboard.", more)
    return
  }
  const clash = event.has_conflict ? `\n\nNote: ${event.conflict_summary ?? "This overlaps with something on your timetable or calendar."}` : ""
  const reply = await talk.choose<SharedEventRSVPStatus | null>(
    `${event.title}\n${eventWhen(event)}${event.location ? `\nWhere: ${event.location}` : ""}${event.description ? `\n\n${event.description}` : ""}${clash}\n\nWill you go?`,
    [
      { label: "Going", value: "going", words: "yes haan" },
      { label: "Interested", value: "interested", words: "maybe" },
      { label: "Not going", value: "declined", words: "no nahi" },
      { label: "Decide later", value: null, words: "later" },
    ],
  )
  if (!reply) return
  const done = await save(talk, () => postJson(
    `/api/calendar/shared-events/${encodeURIComponent(event.event_id)}/rsvp`, { status: reply, sync_to_calendar: true }, "Failed to save your reply.",
  ))
  if (done) talk.say(`Saved. Your reply to ${event.title}: ${{ going: "Going", interested: "Interested", declined: "Not going" }[reply]}.`, more)
}

/** What a typed sentence is about. The first match wins, so "cancel my group meeting" is not a new meeting. */
export function topicOf(typed: string): Topic | undefined {
  const tests: [Topic, RegExp][] = [
    ["bookings", /\b(cancel|reschedul\w*|postpone|shift|change|confirm|bookings|requests?)\b/i],
    ["group", /\b(group|team|classmates?|friends?)\b/i],
    ["goal", /\b(goals?|study|padhai)\b/i],
    ["events", /\b(events?|workshops?|seminars?|fest|rsvp)\b/i],
    ["appointment", /\b(prof\w*|faculty|sir|ma'?am|teacher|appointments?|meet|meeting|book|booking|milna)\b/i],
  ]
  return tests.find(([, test]) => test.test(typed))?.[0]
}

const MENU: Record<Topic, string> = {
  appointment: "Meet a professor",
  group: "Set up a group meeting",
  bookings: "Change or cancel a booking",
  goal: "Set a study goal",
  events: "Reply to a campus event",
}

export const topicsFor = (me: Me): Topic[] =>
  me.isFaculty ? ["bookings", "group", "events"] : [...TOPICS]

/** The whole conversation. It ends only when the page is left. */
export async function bookingScript(talk: Talk, me: Me, start?: Topic) {
  const topics = topicsFor(me)
  let topic: Topic | "ask" | undefined = start && topics.includes(start) ? start : undefined
  let question = "Hi! I can help you with meetings and bookings. What would you like to do?"
  if (topic) talk.say("Hi! Let's get this done.")
  for (;;) {
    topic ??= await talk.choose<Topic | "ask">(question, [
      ...topics.map((value) => ({
        value, label: value === "bookings" && me.isFaculty ? "Requests and bookings" : MENU[value],
      })),
      { label: "Something else", value: "ask" as const, words: "other" },
    ], (typed) => {
      const meant = topicOf(typed)
      return meant && topics.includes(meant) ? meant : "ask"
    })
    if (topic === "ask") {
      talk.say("The AI Assistant can answer other questions.", { href: "/", label: "Open AI Assistant" })
    } else {
      const run: Record<Topic, () => Promise<void>> = {
        appointment: () => bookAppointment(talk),
        group: () => bookGroup(talk, me),
        bookings: () => manageBookings(talk, me),
        goal: () => setGoal(talk),
        events: () => answerEvent(talk),
      }
      await run[topic]()
    }
    topic = undefined
    question = "Anything else?"
  }
}
