/** Days as YYYY-MM-DD on the campus calendar, wherever the reader is. */

const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" })
const label = new Intl.DateTimeFormat("en-IN", { timeZone: "UTC", weekday: "short", day: "numeric", month: "short" })

const at = (day: string) => new Date(`${day}T00:00:00Z`)

export const campusToday = () => today.format(new Date())

export function addDays(day: string, count: number): string {
  const moved = at(day)
  moved.setUTCDate(moved.getUTCDate() + count)
  return moved.toISOString().slice(0, 10)
}

/** Thu, 1 Jan */
export const dayLabel = (day: string) => label.format(at(day))

/** The next days that are not a weekend, today included. */
export function nextWeekdays(count: number, from = campusToday()): string[] {
  const days: string[] = []
  for (let day = from; days.length < count; day = addDays(day, 1)) {
    if (![0, 6].includes(at(day).getUTCDay())) days.push(day)
  }
  return days
}
