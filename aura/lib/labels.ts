import { dayLabel } from "@/lib/booking-chat/days"

/** "pending_confirmation" and "PAUSED" as people write them: "Pending confirmation", "Paused". */
export function humanize(value: string): string {
  const words = value.replace(/_/g, " ").trim().toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

interface Timed {
  start_at: string
  end_at: string
  date?: string | null
  start_time?: string | null
  end_time?: string | null
}

/** The campus day and times of a booking or an event. */
export function whenOf(item: Timed) {
  return {
    day: item.date ?? item.start_at.slice(0, 10),
    start: item.start_time ?? item.start_at.slice(11, 16),
    end: item.end_time ?? item.end_at.slice(11, 16),
  }
}

/** "Thu, 1 Jan" for a day or a timestamp, and the text itself when it is neither. */
export function shortDay(value: string): string {
  const day = value.slice(0, 10)
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && !Number.isNaN(Date.parse(day)) ? dayLabel(day) : value
}

/** How much AURA may do to a calendar by itself, by automation level. */
export const AUTOMATION_NAMES: Record<number, string> = {
  0: "AURA only suggests",
  1: "AURA asks before every change",
  2: "AURA makes small changes you allowed",
  3: "AURA makes larger changes you allowed",
}
