"use client"

import { useId, useState, type ReactNode } from "react"
import { BookOpen, FlaskConical, MapPin, Plus, Users, type LucideIcon } from "lucide-react"
import type { TimetableSlot } from "@/hooks/use-timetable"
import { campusNow, DAY_NAMES, isElective, slotsOn } from "@/lib/class-day"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { StatusPill } from "@/components/ui/aura-primitives"

const WEEKDAYS = DAY_NAMES.slice(0, 5)

const SESSIONS = {
  lecture: { one: "Lecture", many: "Lectures", icon: BookOpen },
  tutorial: { one: "Tutorial", many: "Tutorials", icon: Users },
  lab: { one: "Lab", many: "Labs", icon: FlaskConical },
} as const satisfies Record<string, { one: string; many: string; icon: LucideIcon }>
type Session = keyof typeof SESSIONS

function sessionOf(slot: TimetableSlot): Session {
  return slot.session_type === "tutorial" || slot.session_type === "lab" ? slot.session_type : "lecture"
}

const accentOf = (slot: TimetableSlot) => (isElective(slot) ? "bg-quiet" : "bg-primary")

/** The week grid shows codes, because full names crowd it. A class someone added may have only a name. */
const labelOf = (slot: TimetableSlot) => slot.course_code || slot.course_name || "Class"

function slotTitle(slot: TimetableSlot): string {
  const name = slot.course_name !== labelOf(slot) ? slot.course_name : null
  return [labelOf(slot), name, isElective(slot) ? "Elective" : "Core", slot.faculty_name].filter(Boolean).join(", ")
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

/** The code on screen, and the full name for screen readers. */
function ClassLabel({ slot }: { slot: TimetableSlot }) {
  const spoken = [slot.course_name !== labelOf(slot) ? slot.course_name : null, isElective(slot) ? "Elective" : null].filter(Boolean)
  return (
    <>
      {labelOf(slot)}
      {spoken.length > 0 ? <span className="sr-only"> {spoken.join(", ")}</span> : null}
    </>
  )
}

/** On a phone a class has the whole line, so it shows its name too. */
function ClassRow({ slot, onClick }: { slot: TimetableSlot; onClick?: () => void }) {
  const name = slot.course_name || labelOf(slot)
  const code = slot.course_code !== name ? slot.course_code : null
  const content = (
    <>
      <span className="w-12 shrink-0 tabular-nums leading-5">
        <span className="block text-sm font-semibold text-foreground">{slot.start_time}</span>
        <span className="block text-xs text-quiet">{slot.end_time}</span>
      </span>
      <span className={cn("w-1 shrink-0 self-stretch rounded-full", accentOf(slot))} aria-hidden="true" />
      <span className="min-w-0 flex-1">
        <span className="block text-pretty text-sm font-semibold leading-5 text-foreground">
          {name}
          {isElective(slot) ? <span className="sr-only"> Elective</span> : null}
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-3 text-xs text-aura-slate">
          {code ? <span>{code}</span> : null}
          {slot.room ? (
            <span className="inline-flex items-center gap-1">
              <MapPin className="size-3" aria-hidden="true" />
              {slot.room}
            </span>
          ) : null}
        </span>
      </span>
      {sessionOf(slot) !== "lecture" ? <StatusPill tone="blue">{SESSIONS[sessionOf(slot)].one}</StatusPill> : null}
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

function ClassCell({ slot, times, onClick }: { slot: TimetableSlot; times?: string; onClick?: () => void }) {
  const classes = "flex w-full gap-2 rounded-md px-1.5 py-1 text-left"
  const inner = (
    <>
      <span className={cn("w-[3px] shrink-0 rounded-full", accentOf(slot))} aria-hidden="true" />
      <span className="min-w-0 flex-1">
        {times ? <span className="block text-2xs font-medium tabular-nums text-aura-slate">{times}</span> : null}
        <span className="line-clamp-2 text-sm font-semibold leading-5 text-foreground"><ClassLabel slot={slot} /></span>
        {slot.room ? <span className="block text-xs leading-4 text-aura-slate">{slot.room}</span> : null}
      </span>
    </>
  )
  return onClick ? (
    <button type="button" onClick={onClick} title={`Edit ${slotTitle(slot)}`} className={cn(classes, "transition-colors hover:bg-muted")}>
      {inner}
    </button>
  ) : (
    <div title={slotTitle(slot)} className={classes}>{inner}</div>
  )
}

function AddHere({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title="Add a class here"
      aria-label={label}
      className="flex min-h-9 w-full items-center justify-center rounded-md text-quiet transition-colors hover:bg-muted hover:text-foreground"
    >
      <Plus className="size-3.5" aria-hidden="true" />
    </button>
  )
}

/** One card for one kind of class. The days line up from card to card, and today is one tinted column. */
function SessionCard({ session, count, today, timed, children }: {
  session: Session
  count: number
  today: number
  /** Whether the first column holds the times. */
  timed: boolean
  children: ReactNode
}) {
  const heading = useId()
  const { one, many, icon: Icon } = SESSIONS[session]
  return (
    <section aria-labelledby={heading} className="rounded-2xl border border-border bg-card px-4 pb-4 pt-3.5 sm:px-5">
      <div className="mb-2 flex items-center gap-2">
        <Icon className="size-4 text-aura-cobalt" aria-hidden="true" />
        <h3 id={heading} className="text-base font-semibold tracking-tight text-foreground">{many}</h3>
        <p className="ml-auto text-xs text-quiet">{count} {count === 1 ? one.toLowerCase() : many.toLowerCase()} a week</p>
      </div>
      <div role="region" aria-labelledby={heading} tabIndex={0} className="chat-v2-scroll overflow-x-auto">
        <table className="w-full min-w-[40rem] table-fixed border-separate border-spacing-0">
          <colgroup>
            <col className="w-14" />
            {WEEKDAYS.map((day) => <col key={day} />)}
          </colgroup>
          <thead>
            <tr>
              {timed ? <th scope="col" className="p-0"><span className="sr-only">Time</span></th> : <td className="p-0" />}
              {WEEKDAYS.map((day, index) => (
                <th
                  key={day}
                  scope="col"
                  aria-current={today === index ? "date" : undefined}
                  className={cn(
                    "px-3.5 py-2 text-left text-xs font-medium",
                    today === index ? "rounded-t-xl bg-accent/55 font-semibold text-accent-foreground" : "text-aura-slate",
                  )}
                >
                  {day}
                  {today === index ? <span className="sr-only"> (today)</span> : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>{children}</tbody>
        </table>
      </div>
    </section>
  )
}

const dayCell = (isToday: boolean, last: boolean) =>
  cn("border-t border-border px-1 py-1.5 align-top", isToday && "bg-accent/55", isToday && last && "rounded-b-xl")

function LectureCard({ slots, today, onEdit, onAdd }: { slots: TimetableSlot[]; today: number } & Pick<WeekScheduleProps, "onEdit" | "onAdd">) {
  const rows = buildGridRows(slots)
  return (
    <SessionCard session="lecture" count={slots.length} today={today} timed>
      {rows.map((row, rowIndex) => (
        <tr key={row.start}>
          <th scope="row" className="border-t border-border py-2.5 text-left align-top text-xs font-normal leading-4 tabular-nums text-quiet">
            <span className="block font-semibold text-foreground">{row.start}</span>
            {row.end}
          </th>
          {WEEKDAYS.map((day, index) => (
            <td key={day} className={dayCell(today === index, rowIndex === rows.length - 1)}>
              {row.cells[index]?.length ? (
                <div className="space-y-1">
                  {row.cells[index].map((slot) => (
                    <ClassCell
                      key={slot.id}
                      slot={slot}
                      times={slot.end_time === row.end ? undefined : `Until ${slot.end_time}`}
                      onClick={onEdit ? () => onEdit(slot) : undefined}
                    />
                  ))}
                </div>
              ) : onAdd ? (
                <AddHere label={`Add a class on ${day} at ${row.start}`} onClick={() => onAdd({ day, start: row.start, end: row.end, session: "lecture" })} />
              ) : null}
            </td>
          ))}
        </tr>
      ))}
    </SessionCard>
  )
}

/** Tutorials and labs are few, so each says its own time instead of filling a grid with empty rows. */
function ByDayCard({ session, slots, today, onEdit, onAdd }: { session: Session; slots: TimetableSlot[]; today: number } & Pick<WeekScheduleProps, "onEdit" | "onAdd">) {
  return (
    <SessionCard session={session} count={slots.length} today={today} timed={false}>
      <tr>
        <td className="border-t border-border" />
        {WEEKDAYS.map((day, index) => (
          <td key={day} className={dayCell(today === index, true)}>
            <div className="space-y-1.5">
              {slotsOn(slots, index).map((slot) => (
                <ClassCell key={slot.id} slot={slot} times={`${slot.start_time} – ${slot.end_time}`} onClick={onEdit ? () => onEdit(slot) : undefined} />
              ))}
              {onAdd ? <AddHere label={`Add a ${SESSIONS[session].one.toLowerCase()} on ${day}`} onClick={() => onAdd({ day, session })} /> : null}
            </div>
          </td>
        ))}
      </tr>
    </SessionCard>
  )
}

/** The week with lectures, tutorials and labs apart, and on a phone one day at a time. */
export function WeekSchedule({ slots, onEdit, onAdd }: WeekScheduleProps) {
  const today = campusNow().day
  const [selectedDay, setSelectedDay] = useState(today < WEEKDAYS.length ? today : 0)
  const daySlots = slotsOn(slots, selectedDay)
  const of = (session: Session) => slots.filter((slot) => sessionOf(slot) === session)
  const lectures = of("lecture")

  return (
    <>
      {/* Phone */}
      <div className="rounded-2xl border border-border bg-card p-4 md:hidden">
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
      <div className="hidden space-y-4 md:block">
        {slots.length === 0 ? (
          <p className="rounded-2xl border border-border bg-card py-8 text-center text-sm text-quiet">No classes scheduled.</p>
        ) : null}
        {lectures.length > 0 ? <LectureCard slots={lectures} today={today} onEdit={onEdit} onAdd={onAdd} /> : null}
        {(["tutorial", "lab"] as const).map((session) => {
          const own = of(session)
          return own.length > 0 ? <ByDayCard key={session} session={session} slots={own} today={today} onEdit={onEdit} onAdd={onAdd} /> : null
        })}
      </div>
    </>
  )
}
