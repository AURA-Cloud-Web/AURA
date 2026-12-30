"use client"

import { Fragment, useState } from "react"
import { MapPin, Plus } from "lucide-react"
import type { TimetableSlot } from "@/hooks/use-timetable"
import { campusNow, DAY_NAMES, isElective, slotsOn } from "@/lib/class-day"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"

const WEEKDAYS = DAY_NAMES.slice(0, 5)

const SESSION_LABELS = { lecture: "Lecture", tutorial: "Tutorial", lab: "Lab" } as const
type Session = keyof typeof SESSION_LABELS

function sessionOf(slot: TimetableSlot): Session {
  return slot.session_type === "tutorial" || slot.session_type === "lab" ? slot.session_type : "lecture"
}

const accentOf = (slot: TimetableSlot) => (isElective(slot) ? "bg-quiet" : "bg-primary")

function slotTitle(slot: TimetableSlot): string {
  return [slot.course_name, isElective(slot) ? "Elective" : "Core", slot.faculty_name].filter(Boolean).join(", ")
}

/** Where a new class goes when someone taps an empty place. */
export interface NewClass {
  day: string
  start?: string
  end?: string
  session?: Session
}

interface WeekScheduleProps {
  slots: TimetableSlot[]
  /** Both are given only while editing. */
  onEdit?: (slot: TimetableSlot) => void
  onAdd?: (at: NewClass) => void
}

interface GridRow {
  start: string
  end: string
  cells: Partial<Record<number, TimetableSlot[]>>
}

function buildGridRows(slots: TimetableSlot[]): GridRow[] {
  const byStart = new Map<string, GridRow>()
  for (const slot of slots) {
    let row = byStart.get(slot.start_time)
    if (!row) {
      row = { start: slot.start_time, end: slot.end_time, cells: {} }
      byStart.set(slot.start_time, row)
    }
    const existing = row.cells[slot.day_of_week] ?? []
    existing.push(slot)
    row.cells[slot.day_of_week] = existing
    if (slot.end_time > row.end) row.end = slot.end_time
  }
  return Array.from(byStart.values()).sort((a, b) => a.start.localeCompare(b.start))
}

function ClassRow({ slot, onClick }: { slot: TimetableSlot; onClick?: () => void }) {
  const content = (
    <>
      <span className="w-12 shrink-0 tabular-nums leading-5">
        <span className="block text-sm font-semibold text-foreground">{slot.start_time}</span>
        <span className="block text-xs text-quiet">{slot.end_time}</span>
      </span>
      <span className={cn("w-1 shrink-0 self-stretch rounded-full", accentOf(slot))} aria-hidden="true" />
      <span className="min-w-0 flex-1">
        <span className="block text-pretty text-sm font-semibold leading-5 text-foreground">
          {slot.course_name}
          {isElective(slot) ? <span className="sr-only"> Elective</span> : null}
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-3 text-xs text-quiet">
          {slot.room ? (
            <span className="inline-flex items-center gap-1 font-medium text-aura-navy-soft">
              <MapPin className="size-3" aria-hidden="true" />
              {slot.room}
            </span>
          ) : null}
          {slot.course_code ? <span>{slot.course_code}</span> : null}
          {sessionOf(slot) !== "lecture" ? <span>{SESSION_LABELS[sessionOf(slot)]}</span> : null}
          {slot.faculty_name ? <span>{slot.faculty_name}</span> : null}
        </span>
      </span>
    </>
  )
  const row = "flex w-full items-start gap-3 py-3 text-left"
  return onClick ? (
    <button type="button" onClick={onClick} className={cn(row, "-mx-2 w-[calc(100%+1rem)] rounded-lg px-2 hover:bg-muted")}>
      {content}
    </button>
  ) : (
    <div className={row}>{content}</div>
  )
}

function GridCell({ slot, rowEnd, onClick }: { slot: TimetableSlot; rowEnd: string; onClick?: () => void }) {
  const classes = "relative flex h-full w-full flex-col justify-center overflow-hidden rounded-lg bg-muted py-2 pl-3.5 pr-2 text-left"
  const inner = (
    <>
      <span className={cn("absolute inset-y-0 left-0 w-1", accentOf(slot))} aria-hidden="true" />
      <span className="text-xs font-semibold leading-4 text-foreground">
        {slot.course_code || slot.course_name}
        {isElective(slot) ? <span className="sr-only"> Elective</span> : null}
      </span>
      {slot.course_code ? <span className="line-clamp-2 text-2xs text-aura-navy-soft">{slot.course_name}</span> : null}
      {slot.room ? <span className="mt-0.5 text-2xs text-quiet">{slot.room}</span> : null}
      {slot.end_time !== rowEnd ? <span className="text-2xs tabular-nums text-quiet">Until {slot.end_time}</span> : null}
    </>
  )
  return onClick ? (
    <button type="button" onClick={onClick} title={`Edit ${slotTitle(slot)}`} className={cn(classes, "ring-1 ring-transparent transition-shadow hover:ring-hover-line")}>
      {inner}
    </button>
  ) : (
    <div title={slotTitle(slot)} className={classes}>{inner}</div>
  )
}

/** The week as a grid, and on a phone as one day at a time. */
export function WeekSchedule({ slots, onEdit, onAdd }: WeekScheduleProps) {
  const today = campusNow().day
  const [selectedDay, setSelectedDay] = useState(today < WEEKDAYS.length ? today : 0)
  const daySlots = slotsOn(slots, selectedDay)

  const sections = (["lecture", "tutorial", "lab"] as const)
    .map((session) => ({ session, rows: buildGridRows(slots.filter((slot) => sessionOf(slot) === session)) }))
    .filter((section) => section.rows.length > 0)

  return (
    <>
      {/* Phone */}
      <div className="md:hidden">
        <div role="group" aria-label="Day" className="grid grid-cols-5 gap-1 rounded-xl bg-muted p-1">
          {WEEKDAYS.map((day, index) => {
            const count = slotsOn(slots, index).length
            return (
              <button
                key={day}
                type="button"
                aria-pressed={selectedDay === index}
                aria-label={`${day}${today === index ? ", today" : ""}, ${count} ${count === 1 ? "class" : "classes"}`}
                onClick={() => setSelectedDay(index)}
                className={cn(
                  "flex h-11 min-w-0 flex-col items-center justify-center rounded-lg text-sm font-medium leading-4 transition-colors",
                  selectedDay === index ? "bg-card text-foreground" : "text-aura-slate",
                )}
              >
                {day.slice(0, 3)}
                <span className={cn("mt-1 size-1.5 rounded-full", today === index ? "bg-primary" : "bg-transparent")} />
              </button>
            )
          })}
        </div>
        {daySlots.length === 0 ? (
          <p className="py-8 text-center text-sm text-quiet">No classes on {WEEKDAYS[selectedDay]}.</p>
        ) : (
          <div className="mt-2 divide-y divide-border">
            {daySlots.map((slot) => (
              <ClassRow key={slot.id} slot={slot} onClick={onEdit ? () => onEdit(slot) : undefined} />
            ))}
          </div>
        )}
        {onAdd ? (
          <Button variant="outline" className="mt-2 w-full border-dashed" onClick={() => onAdd({ day: WEEKDAYS[selectedDay] })}>
            <Plus aria-hidden="true" /> Add a class on {WEEKDAYS[selectedDay]}
          </Button>
        ) : null}
      </div>

      {/* Tablet and laptop */}
      <div role="region" aria-label="Weekly timetable" tabIndex={0} className="chat-v2-scroll hidden overflow-x-auto md:block">
        <table className="w-full min-w-[40rem] table-fixed border-separate border-spacing-1">
          <colgroup>
            <col className="w-12" />
            {WEEKDAYS.map((day) => <col key={day} />)}
          </colgroup>
          <thead>
            <tr>
              <th aria-hidden="true" className="p-0" />
              {WEEKDAYS.map((day, index) => (
                <th
                  key={day}
                  scope="col"
                  aria-current={today === index ? "date" : undefined}
                  className={cn(
                    "rounded-lg py-1.5 text-xs font-semibold",
                    today === index ? "bg-accent text-accent-foreground" : "text-aura-slate",
                  )}
                >
                  {day}
                  {today === index ? <span className="sr-only"> (today)</span> : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sections.length === 0 ? (
              <tr>
                <td colSpan={WEEKDAYS.length + 1} className="py-8 text-center text-sm text-quiet">
                  No classes scheduled.
                </td>
              </tr>
            ) : null}

            {sections.map(({ session, rows }) => (
              <Fragment key={session}>
                <tr>
                  <th scope="colgroup" colSpan={WEEKDAYS.length + 1} className="pb-0.5 pt-3 text-left text-xs font-semibold text-aura-slate">
                    {SESSION_LABELS[session]}
                  </th>
                </tr>
                {rows.map((row) => (
                  <tr key={row.start} className="h-[4.25rem]">
                    <td className="pt-2 align-top text-2xs tabular-nums text-quiet">
                      <span className="block font-medium text-aura-navy-soft">{row.start}</span>
                      {row.end}
                    </td>
                    {WEEKDAYS.map((day, index) => (
                      <td key={day} className="h-[4.25rem] p-0 align-middle">
                        {row.cells[index]?.length ? (
                          <div className="flex h-full flex-col gap-1">
                            {row.cells[index].map((slot) => (
                              <GridCell key={slot.id} slot={slot} rowEnd={row.end} onClick={onEdit ? () => onEdit(slot) : undefined} />
                            ))}
                          </div>
                        ) : onAdd ? (
                          <button
                            type="button"
                            onClick={() => onAdd({ day, start: row.start, end: row.end, session })}
                            title="Add a class here"
                            aria-label={`Add a class on ${day} at ${row.start}`}
                            className="flex h-full w-full items-center justify-center rounded-lg border border-dashed border-input text-quiet transition-colors hover:border-aura-cobalt hover:text-aura-cobalt"
                          >
                            <Plus className="size-4" aria-hidden="true" />
                          </button>
                        ) : null}
                      </td>
                    ))}
                  </tr>
                ))}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
