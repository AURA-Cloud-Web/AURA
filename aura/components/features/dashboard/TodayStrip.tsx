"use client"

import { useEffect, useState } from "react"
import { MapPin } from "lucide-react"
import type { TimetableSlot } from "@/hooks/use-timetable"
import { campusNow, DAY_NAMES, isElective, minutesOf, nextClass, slotsOn, startsLabel } from "@/lib/class-day"
import { cn } from "@/lib/utils"

const HOUR = 60

/** What is next, and the shape of the whole day on one line. */
export function TodayStrip({ slots, noun = "class" }: { slots: TimetableSlot[]; noun?: "class" | "session" }) {
  const [now, setNow] = useState(() => campusNow())
  useEffect(() => {
    const timer = setInterval(() => setNow(campusNow()), 30_000)
    return () => clearInterval(timer)
  }, [])

  const next = nextClass(slots, now)
  if (!next) return null

  const today = slotsOn(slots, now.day)
  const many = noun === "class" ? "classes" : "sessions"
  const left = today.filter((slot) => slot.end_time > now.time).length
  const summary =
    today.length === 0 ? `No ${many} today`
    : left === 0 ? `Done for today, ${today.length} of ${today.length} ${many}`
    : `${left} of ${today.length} ${today.length === 1 ? noun : many} left today`

  // The line covers the day that the next class is on, so it is never empty.
  const shownDay = (now.day + next.daysAhead) % 7
  const shown = next.daysAhead === 0 ? today : slotsOn(slots, shownDay)
  const from = Math.floor(Math.min(8 * HOUR, minutesOf(shown[0].start_time)) / HOUR) * HOUR
  const to = Math.ceil(Math.max(18 * HOUR, ...shown.map((slot) => minutesOf(slot.end_time))) / HOUR) * HOUR
  const at = (minutes: number) => ((minutes - from) / (to - from)) * 100
  const minute = minutesOf(now.time)
  const showNow = next.daysAhead === 0 && minute >= from && minute <= to

  return (
    <section aria-label="Next up" className="rounded-2xl border border-border bg-card p-4 sm:p-5">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-1">
        <div className="min-w-0">
          <p className="text-sm font-medium text-aura-cobalt">{startsLabel(next, now)}</p>
          <p className="mt-0.5 text-pretty text-xl font-semibold leading-snug tracking-tight text-foreground sm:text-2xl">
            {next.slot.course_name || next.slot.course_code}
          </p>
          <p className="mt-1 flex items-center gap-4 text-sm text-aura-slate">
            {next.slot.course_name && next.slot.course_code && next.slot.course_name !== next.slot.course_code ? <span>{next.slot.course_code}</span> : null}
            {next.slot.room ? (
              <span className="flex items-center gap-1.5">
                <MapPin className="size-3.5" aria-hidden="true" /> {next.slot.room}
              </span>
            ) : null}
          </p>
        </div>
        <p className="text-sm text-aura-slate">{summary}</p>
      </div>

      <div className="mt-4" aria-hidden="true">
        <div className="relative h-3 rounded-full bg-muted">
          {shown.map((slot) => {
            const past = next.daysAhead === 0 && slot.end_time <= now.time
            return (
              <span
                key={slot.id}
                title={`${slot.course_name}, ${slot.start_time} to ${slot.end_time}`}
                className={cn(
                  "absolute inset-y-0 rounded-full border-2 border-muted",
                  isElective(slot) ? "bg-quiet" : "bg-primary",
                  past && "opacity-35",
                )}
                style={{ left: `${at(minutesOf(slot.start_time))}%`, width: `${at(minutesOf(slot.end_time)) - at(minutesOf(slot.start_time))}%` }}
              />
            )
          })}
          {showNow ? <span className="absolute -inset-y-1 w-0.5 rounded-full bg-foreground" style={{ left: `${at(minute)}%` }} /> : null}
        </div>
        <div className="mt-1.5 flex justify-between text-2xs tabular-nums text-quiet">
          <span>{String(from / HOUR).padStart(2, "0")}:00</span>
          <span>{next.daysAhead === 0 ? "Today" : DAY_NAMES[shownDay]}</span>
          <span>{String(to / HOUR).padStart(2, "0")}:00</span>
        </div>
      </div>
    </section>
  )
}
