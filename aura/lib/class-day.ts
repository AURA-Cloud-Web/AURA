import type { TimetableSlot } from "@/hooks/use-timetable"

/** The campus week, Monday first, wherever the reader is. */
export const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const

const weekday = new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Kolkata", weekday: "long" })
const clock = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false })

export interface CampusNow {
  /** 0 is Monday, 6 is Sunday. */
  day: number
  /** "14:05" */
  time: string
}

export function campusNow(at = new Date()): CampusNow {
  const day = DAY_NAMES.indexOf(weekday.format(at) as (typeof DAY_NAMES)[number])
  return { day: Math.max(0, day), time: clock.format(at) }
}

export const minutesOf = (time: string) => Number(time.slice(0, 2)) * 60 + Number(time.slice(3, 5))

export const slotsOn = (slots: TimetableSlot[], day: number) =>
  slots.filter((slot) => slot.day_of_week === day).sort((a, b) => a.start_time.localeCompare(b.start_time))

/** The class that is on now or comes next, looking up to a week ahead. */
export function nextClass(slots: TimetableSlot[], now: CampusNow): { slot: TimetableSlot; daysAhead: number } | null {
  for (let daysAhead = 0; daysAhead <= 7; daysAhead++) {
    const slot = slotsOn(slots, (now.day + daysAhead) % 7).find((s) => daysAhead > 0 || s.end_time > now.time)
    if (slot) return { slot, daysAhead }
  }
  return null
}

/** "On now", "In 25 min", "At 14:00", "Tomorrow at 09:00", "Monday at 09:00" */
export function startsLabel({ slot, daysAhead }: { slot: TimetableSlot; daysAhead: number }, now: CampusNow): string {
  if (daysAhead === 0) {
    const wait = minutesOf(slot.start_time) - minutesOf(now.time)
    if (wait <= 0) return `On now, until ${slot.end_time}`
    return wait <= 60 ? `In ${wait} min` : `At ${slot.start_time}`
  }
  return `${daysAhead === 1 ? "Tomorrow" : DAY_NAMES[(now.day + daysAhead) % 7]} at ${slot.start_time}`
}

export const isElective = (slot: TimetableSlot) => (slot.course_type ?? "").toLowerCase().includes("elective")
