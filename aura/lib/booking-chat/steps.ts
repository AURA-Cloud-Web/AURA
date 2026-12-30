import type { Choice, Talk } from "@/hooks/use-guided-chat"
import type { DirectoryParticipant } from "@/lib/chat-types"
import { searchCalendarDirectory } from "@/lib/api/calendar-bookings-client"
import { addDays, campusToday, dayLabel, nextWeekdays } from "./days"

/** Who is talking. */
export interface Me {
  erpId: string
  isFaculty: boolean
}

export interface Slot {
  date: string
  start_time: string
  end_time: string
  start_at: string
  end_at: string
  duration_minutes: number
  location?: string | null
  detail?: string
}

export type LoadSlots = (from: string, to: string) => Promise<{ slots: Slot[]; warnings?: string[] }>

/** The answer, or nothing after telling the person what went wrong. */
export async function attempt<T>(talk: Talk, work: Promise<T>, doing?: string): Promise<T | undefined> {
  try {
    return await talk.wait(work, doing)
  } catch (err) {
    // The browser reports a lost connection as a TypeError with its own wording.
    talk.say(err instanceof Error && !(err instanceof TypeError)
      ? err.message
      : "I couldn't reach AURA. Check your connection and try again.")
    return undefined
  }
}

const YES = "yes y haan ha han ok okay sure"
export const NO = "no n nahi nahin dont"

/** Nothing is saved without this. `change` offers a way back that keeps the rest. */
export function confirmStep(talk: Talk, summary: string, yes: string, change?: string) {
  const choices: Choice<"yes" | "change" | "no">[] = [{ label: yes, value: "yes", words: YES }]
  if (change) choices.push({ label: change, value: "change" })
  choices.push({ label: "No, leave it", value: "no", words: NO })
  return talk.choose(summary, choices)
}

/** Saves, and offers to try again for as long as it fails and the person wants to. */
export async function save<T>(talk: Talk, work: () => Promise<T>, otherwise?: string, doing = "Saving…"): Promise<T | "change" | undefined> {
  for (;;) {
    const saved = await attempt(talk, work(), doing)
    if (saved !== undefined) return saved
    const next = await talk.choose("That was not saved. What would you like to do?", [
      { label: "Try again", value: "again" as const },
      ...(otherwise ? [{ label: otherwise, value: "change" as const }] : []),
      { label: "Leave it", value: "stop" as const, words: NO },
    ])
    if (next === "change") return "change"
    if (next === "stop") return undefined
  }
}

const personDetail = (person: DirectoryParticipant) => person.department ?? undefined

export async function pickPerson(talk: Talk, question: string, role: "faculty" | "all"): Promise<DirectoryParticipant> {
  let prompt = question
  for (;;) {
    const typed = await talk.ask(prompt, {
      placeholder: role === "faculty" ? "Name, initials or email" : "Name or student ID",
      check: (text) => (text.length < 2 ? "Please type at least two letters." : undefined),
    })
    const found = await attempt(talk, searchCalendarDirectory(typed, role), "Looking them up…")
    // Students can't search for each other, but the backend takes a classmate's ID as it is.
    const id = /^(\d{9})(@dau\.ac\.in)?$/i.exec(typed)?.[1]
    if (id && role === "all" && found?.length === 0) {
      return { erp_id: id, full_name: id, role: "student" } as DirectoryParticipant
    }
    if (found?.length) {
      const chosen = await talk.choose<DirectoryParticipant | null>("Who do you mean?", [
        ...found.slice(0, 8).map((person) => ({ label: person.full_name, value: person, detail: personDetail(person) })),
        { label: "Search again", value: null },
      ])
      if (chosen) return chosen
      prompt = "Okay, who are you looking for?"
    } else {
      prompt = found ? `I couldn't find "${typed}". Try another spelling.` : "Please type the name again."
    }
  }
}

/** AURA plans up to 30 days ahead unless a professor's own rules say otherwise. */
const HORIZON_DAYS = 30

export async function pickDate(talk: Talk, question: string, latest = HORIZON_DAYS): Promise<string> {
  const min = campusToday()
  const max = addDays(min, latest)
  return talk.ask(question, {
    input: "date",
    min,
    check: (day) => {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return "Please pick a date from the calendar."
      if (day < min) return "That day has passed. Please pick a later one."
      if (day > max) return `Please pick a day up to ${dayLabel(max)}.`
      return undefined
    },
  })
}

const timeOf = (slot: Slot) => `${slot.start_time} – ${slot.end_time}`
export const whenOf = (slot: Pick<Slot, "date" | "start_time" | "end_time">) =>
  `${dayLabel(slot.date)}, ${slot.start_time} – ${slot.end_time}`

/** A few times on each of the first days, not eight in a row on one morning. */
export function spread(slots: Slot[], perDay = 2, most = 8): Slot[] {
  const used = new Map<string, number>()
  return slots.filter((slot) => {
    const count = used.get(slot.date) ?? 0
    used.set(slot.date, count + 1)
    return count < perDay
  }).slice(0, most)
}

/** A free time, or nothing when the person gives up. */
export async function pickSlot(talk: Talk, load: LoadSlots): Promise<Slot | undefined> {
  const told = new Set<string>()
  let question = "Which day suits you?"
  for (;;) {
    const first = campusToday()
    const day = await talk.choose<string>(question, [
      { label: "Suggest a time", value: "suggest", words: "any anytime soonest earliest first" },
      ...nextWeekdays(5).map((value) => ({
        label: dayLabel(value),
        value,
        detail: value === first ? "Today" : value === addDays(first, 1) ? "Tomorrow" : undefined,
        words: value === first ? "today aaj" : value === addDays(first, 1) ? "tomorrow kal" : undefined,
      })),
      { label: "Another date", value: "date" },
      { label: "Leave it", value: "stop", words: NO },
    ])
    if (day === "stop") return undefined
    const from = day === "suggest" ? first : day === "date" ? await pickDate(talk, "Pick the date.") : day
    const found = await attempt(talk, load(from, day === "suggest" ? addDays(first, 13) : from), "Checking free times…")
    question = "Would you like to try another day?"
    if (!found) continue
    for (const warning of found.warnings ?? []) {
      if (!told.has(warning)) talk.say(`Note: ${warning}`)
      told.add(warning)
    }
    const open = [...found.slots].sort((a, b) => a.start_at.localeCompare(b.start_at))
    if (!open.length) {
      talk.say(day === "suggest"
        ? "I found no free time in the next two weeks."
        : `I found no free time on ${dayLabel(from)}.`)
      continue
    }
    const slot = await talk.choose<Slot | null>(
      day === "suggest" ? "These times are free. Which one do you want?" : `These times are free on ${dayLabel(from)}.`,
      [
        ...(day === "suggest" ? spread(open) : open).map((value) => ({
          label: day === "suggest" ? whenOf(value) : timeOf(value),
          value,
          detail: value.detail ?? value.location ?? undefined,
        })),
        { label: "Another day", value: null },
      ],
    )
    if (slot) return slot
    question = "Which day suits you?"
  }
}
