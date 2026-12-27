"use client"

import { useState } from "react"
import { useRouter } from "next/navigation"
import Link from "next/link"
import {
  CalendarDays,
  Loader2,
  Sparkles,
  Settings2,
  Pencil,
  Plus,
  CalendarCheck2,
  Clock,
  MapPin,
  Target,
} from "lucide-react"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { useTimetable, TimetableSlot } from "@/hooks/use-timetable"
import { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { TimetableSetupCard } from "@/components/features/dashboard/TimetableSetupCard"
import { TimetableEditModal } from "@/components/features/dashboard/TimetableEditModal"
import { KpiTile } from "@/components/ui/aura-primitives"

const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"] as const
const DAY_SHORT_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri"] as const

const SETUP_PROMPT =
  "I'd like to set up my personal timetable — please ask me for my section and electives."

function todayDayOfWeek(): number {
  const istWeekday = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Kolkata",
    weekday: "short",
  }).format(new Date())

  const dayMap: Record<string, number> = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4 }
  return dayMap[istWeekday] ?? 0
}

function currentIstTimeHHMM(): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date())
}

function isElective(slot: TimetableSlot): boolean {
  return (slot.course_type ?? "").toLowerCase().includes("elective")
}

function slotAccentBar(slot: TimetableSlot): string {
  if (slot.session_type === "lab" || slot.session_type === "tutorial") return "bg-emerald-600"
  if (isElective(slot)) return "bg-indigo-500"
  return "bg-primary"
}

function ClassCard({ slot, onClick }: { slot: TimetableSlot; onClick?: () => void }) {
  const content = (
    <div className="flex items-stretch gap-3">
      <div className="flex w-14 shrink-0 flex-col justify-center border-r border-border pr-2.5 text-right">
        <span className="text-[11px] font-bold text-aura-navy">{slot.start_time}</span>
        <span className="text-[10px] text-quiet">{slot.end_time}</span>
      </div>
      <span className={`w-1 shrink-0 rounded-full ${slotAccentBar(slot)}`} aria-hidden="true" />
      <div className="min-w-0 flex-1 py-0.5">
        <p className="text-xs font-semibold leading-snug text-aura-navy">
          {slot.course_name}
          {slot.course_code ? ` (${slot.course_code})` : ""}
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-quiet">
          {slot.room ? (
            <span className="inline-flex items-center gap-1 font-medium text-aura-cobalt">
              <MapPin className="size-3" />
              {slot.room}
            </span>
          ) : null}
          {slot.faculty_name ? <span className="truncate">{slot.faculty_name}</span> : null}
        </div>
      </div>
    </div>
  )

  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2.5 text-left transition-colors hover:border-hover-line hover:bg-card hover:ring-1 hover:ring-aura-cobalt/30"
      >
        {content}
      </button>
    )
  }

  return (
    <div className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-2.5 transition-colors hover:bg-card">
      {content}
    </div>
  )
}

function GridCell({ slot, onClick }: { slot: TimetableSlot; onClick?: () => void }) {
  const accent = slotAccentBar(slot)
  const classes = `relative flex h-full w-full flex-col items-center justify-center gap-0.5 overflow-hidden rounded-lg border border-border bg-aura-surface-subtle px-1.5 py-2 text-center leading-tight transition-all ${
    onClick ? "hover:border-hover-line hover:bg-card hover:ring-1 hover:ring-aura-cobalt/40" : "hover:border-input hover:bg-card"
  }`
  const inner = (
    <>
      <span className={`absolute inset-y-1.5 left-1 w-0.5 rounded-full ${accent}`} aria-hidden="true" />
      <p className="pl-1 text-[10px] font-semibold text-aura-navy">
        {slot.course_code || slot.course_name}
      </p>
      {slot.room ? <p className="pl-1 text-[9px] text-quiet">{slot.room}</p> : null}
    </>
  )
  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        title={`${slot.course_name}${slot.faculty_name ? ` • ${slot.faculty_name}` : ""} — tap to edit`}
        className={classes}
      >
        {inner}
      </button>
    )
  }
  return (
    <div title={`${slot.course_name}${slot.faculty_name ? ` • ${slot.faculty_name}` : ""}`} className={classes}>
      {inner}
    </div>
  )
}

function EmptyCell({ onClick }: { onClick?: () => void }) {
  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        title="Add a class here"
        className="flex h-full w-full items-center justify-center rounded-lg border border-dashed border-input py-2 text-quiet transition-colors hover:border-aura-cobalt hover:bg-accent hover:text-aura-cobalt"
      >
        <Plus className="size-3" />
      </button>
    )
  }
  return (
    <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-border/80 py-2">
      <span className="text-[10px] text-quiet">–</span>
    </div>
  )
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

interface TimetableCardProps {
  activeGoalsCount?: number
  pendingApprovalsCount?: number
  onOpenGoals?: () => void
}

export function TimetableCard({
  activeGoalsCount,
  pendingApprovalsCount = 0,
  onOpenGoals,
}: TimetableCardProps = {}) {
  const { data, loading, hasLoadedOnce, refreshing, error, refetch } = useTimetable()
  const router = useRouter()
  const { status: calendarStatus } = useGoogleCalendarSync()

  const todayIndex = todayDayOfWeek()
  const [selectedDay, setSelectedDay] = useState(todayIndex)
  const [showManualSetup, setShowManualSetup] = useState(false)
  const [editMode, setEditMode] = useState(false)

  const [activeEdit, setActiveEdit] = useState<
    | { mode: "edit"; slot: TimetableSlot }
    | { mode: "add"; day: string; start?: string; end?: string }
    | null
  >(null)

  const handlePersonalizeInChat = () => {
    router.push(`/?prompt=${encodeURIComponent(SETUP_PROMPT)}`)
  }

  const handleSaved = () => {
    setActiveEdit(null)
    void refetch()
  }

  if (loading && !data && !hasLoadedOnce) {
    return (
      <div className="rounded-2xl border border-border bg-card p-5">
        <RowsSkeleton label="Loading your timetable…" rows={7} className="p-0" />
      </div>
    )
  }

  if (showManualSetup) {
    return (
      <TimetableSetupCard
        availableLabGroups={data?.lab_groups_available}
        onComplete={() => {
          setShowManualSetup(false)
          void refetch()
        }}
      />
    )
  }

  const allSlots = data?.timetable ?? []
  const needsConfiguration = Boolean(data?.needs_configuration || data?.is_common)

  const getSlotsForDay = (dayIndex: number) =>
    allSlots
      .filter((slot) => slot.day_of_week === dayIndex)
      .slice()
      .sort((a, b) => a.start_time.localeCompare(b.start_time))

  const todaySlots = getSlotsForDay(todayIndex)
  const nowHHMM = currentIstTimeHHMM()
  const nextClass = todaySlots.find((s) => s.end_time > nowHHMM) ?? null
  const mobileEntries = getSlotsForDay(selectedDay)

  const coreSlots = allSlots.filter(
    (slot) => !isElective(slot) && slot.session_type !== "lab" && slot.session_type !== "tutorial",
  )
  const electiveSlots = allSlots.filter(
    (slot) => isElective(slot) && slot.session_type !== "lab" && slot.session_type !== "tutorial",
  )
  const labSlots = allSlots.filter(
    (slot) => slot.session_type === "lab" || slot.session_type === "tutorial",
  )
  const coreRows = buildGridRows(coreSlots)
  const electiveRows = buildGridRows(electiveSlots)
  const labRows = buildGridRows(labSlots)

  return (
    <div className="space-y-4">
      {/* Real-Data Academic Overview Strip */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <KpiTile
          label="Next Class"
          value={nextClass ? (nextClass.course_code || nextClass.course_name) : "All clear"}
          detail={
            nextClass
              ? `${nextClass.start_time}–${nextClass.end_time}${nextClass.room ? ` · ${nextClass.room}` : ""}`
              : todaySlots.length > 0
                ? "Done for today"
                : `No classes on ${DAY_NAMES[todayIndex]}`
          }
          icon={<Clock className="size-4" />}
          tone="blue"
        />
        <KpiTile
          label="Today's Schedule"
          value={`${todaySlots.length} ${todaySlots.length === 1 ? "class" : "classes"}`}
          detail={`${DAY_NAMES[todayIndex]} · ${allSlots.length} weekly slots`}
          icon={<CalendarDays className="size-4" />}
          tone="neutral"
        />
        {typeof activeGoalsCount === "number" && onOpenGoals ? (
          <KpiTile
            label="Study Goals"
            value={`${activeGoalsCount} active`}
            detail={
              pendingApprovalsCount > 0
                ? `${pendingApprovalsCount} pending approval`
                : calendarStatus === "connected"
                  ? "Calendar synced"
                  : "Manage automation"
            }
            icon={<Target className="size-4" />}
            tone={pendingApprovalsCount > 0 ? "warning" : "success"}
            onClick={onOpenGoals}
          />
        ) : (
          <KpiTile
            label="Calendar Sync"
            value={calendarStatus === "connected" ? "Connected" : "Not linked"}
            detail={calendarStatus === "connected" ? "Auto-sync active" : "Connect in Settings"}
            icon={<CalendarCheck2 className="size-4" />}
            tone={calendarStatus === "connected" ? "success" : "warning"}
            onClick={() => router.push("/settings/calendar")}
          />
        )}
      </div>

      {/* Main Timetable Card */}
      <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <CalendarDays className="size-4 shrink-0 text-aura-cobalt" />
            <h2 className="text-sm font-semibold text-aura-navy">My Timetable</h2>
            {calendarStatus === "connected" && (
              <span
                title="Changes here keep your Google Calendar in sync"
                className="hidden items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-600 sm:inline-flex"
              >
                <CalendarCheck2 className="size-3" /> Synced
              </span>
            )}
            {refreshing && (
              <span className="inline-flex items-center gap-1 text-[10px] text-quiet">
                <Loader2 className="size-3 animate-spin text-aura-cobalt" /> Updating…
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {editMode && (
              <button
                type="button"
                onClick={() => setActiveEdit({ mode: "add", day: DAY_NAMES[todayIndex] })}
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-[11px] font-semibold text-aura-cobalt-hover hover:bg-blue-100"
              >
                <Plus className="size-3" /> Add class
              </button>
            )}
            <button
              type="button"
              onClick={() => setEditMode((v) => !v)}
              className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                editMode
                  ? "border-blue-200 bg-accent text-aura-cobalt-hover"
                  : "border-border bg-aura-surface-subtle text-aura-slate hover:border-hover-line hover:text-aura-navy"
              }`}
            >
              <Pencil className="size-3" /> {editMode ? "Done" : "Edit"}
            </button>
            <button
              type="button"
              onClick={() => setShowManualSetup(true)}
              className="inline-flex items-center gap-1 rounded-lg border border-border bg-aura-surface-subtle px-2.5 py-1 text-[11px] font-semibold text-aura-slate transition-colors hover:border-hover-line hover:text-aura-navy"
            >
              <Settings2 className="size-3" /> Customize
            </button>
          </div>
        </div>

        {editMode && (
          <p className="mb-3 text-[11px] leading-relaxed text-quiet">
            Tap any class to edit or remove it, or tap a blank slot to add one.
            {calendarStatus === "not_connected" && (
              <>
                {" "}
                <Link href="/settings/calendar" className="font-medium text-aura-cobalt underline underline-offset-2">
                  Connect Google Calendar
                </Link>{" "}
                to keep changes synced automatically.
              </>
            )}
          </p>
        )}

        {needsConfiguration && !loading && !error && (
          <button
            type="button"
            onClick={handlePersonalizeInChat}
            className="mb-4 flex w-full items-start gap-2 rounded-xl border border-blue-200 bg-accent/70 px-3.5 py-2.5 text-left transition-colors hover:bg-accent"
          >
            <Sparkles className="mt-0.5 size-3.5 shrink-0 text-aura-cobalt" />
            <span className="text-xs leading-relaxed text-aura-navy-soft">
              {data?.is_common
                ? "Choose your section to see section-specific classes. "
                : "Your core schedule is set — "}
              Tell AURA your section and electives in chat to personalize it.
            </span>
          </button>
        )}

        {error && data ? (
          <p className="mb-3 text-xs text-destructive">
            {error}{" "}
            <button type="button" onClick={() => refetch()} className="font-semibold underline underline-offset-2">
              Retry
            </button>
          </p>
        ) : null}

        {error && !data ? (
          <p className="text-xs text-quiet">
            Unable to load timetable right now.{" "}
            <button type="button" onClick={() => refetch()} className="font-semibold text-aura-cobalt underline underline-offset-2">
              Try again
            </button>
          </p>
        ) : (
          <>
            {/* MOBILE VIEW: Day Selector + Agenda Timeline */}
            <div className="block md:hidden">
              <div className="mb-4 flex snap-x gap-1.5 overflow-x-auto pb-1">
                {DAY_SHORT_NAMES.map((day, idx) => {
                  const isSelected = selectedDay === idx
                  const isToday = todayIndex === idx
                  return (
                    <button
                      key={day}
                      type="button"
                      onClick={() => setSelectedDay(idx)}
                      className={`inline-flex shrink-0 snap-start items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                        isSelected
                          ? "bg-primary text-primary-foreground shadow-2xs"
                          : "border border-border bg-aura-surface-subtle text-aura-slate hover:bg-accent hover:text-aura-navy"
                      }`}
                    >
                      <span>{day}</span>
                      {isToday ? (
                        <span
                          className={`size-1.5 rounded-full ${isSelected ? "bg-primary-foreground" : "bg-primary"}`}
                          aria-label="Today"
                        />
                      ) : null}
                    </button>
                  )
                })}
              </div>
              {mobileEntries.length === 0 ? (
                <p className="py-6 text-center text-xs text-quiet">No classes scheduled.</p>
              ) : (
                <div className="flex flex-col gap-2">
                  {mobileEntries.map((slot) => (
                    <ClassCard
                      key={slot.id}
                      slot={slot}
                      onClick={editMode ? () => setActiveEdit({ mode: "edit", slot }) : undefined}
                    />
                  ))}
                </div>
              )}
              {editMode && (
                <button
                  type="button"
                  onClick={() => setActiveEdit({ mode: "add", day: DAY_NAMES[selectedDay] })}
                  className="mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-input py-2 text-xs font-medium text-quiet hover:border-aura-cobalt hover:text-aura-cobalt"
                >
                  <Plus className="size-3.5" /> Add a class on {DAY_NAMES[selectedDay]}
                </button>
              )}
            </div>

            {/* DESKTOP VIEW: Scrollable Weekly Grid */}
            <div role="region" aria-label="Weekly timetable" tabIndex={0} className="chat-v2-scroll hidden overflow-x-auto md:block">
              <table className="w-full table-fixed border-separate border-spacing-1.5">
                <colgroup>
                  <col className="w-14" />
                  {DAY_NAMES.map((day) => (
                    <col key={day} />
                  ))}
                </colgroup>
                <thead className="sticky top-0 z-10 bg-card">
                  <tr>
                    <th aria-hidden className="p-0" />
                    {DAY_NAMES.map((day, idx) => (
                      <th
                        key={day}
                        className={`rounded-lg py-1.5 text-xs font-semibold ${
                          todayIndex === idx
                            ? "bg-accent text-aura-cobalt-hover ring-1 ring-blue-200/70"
                            : "text-quiet"
                        }`}
                      >
                        <span>{day}</span>
                        {todayIndex === idx ? (
                          <span className="ml-1.5 rounded-full bg-primary px-1.5 py-0.5 text-[9px] font-bold uppercase text-primary-foreground">
                            Today
                          </span>
                        ) : null}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {coreRows.length === 0 ? (
                    <tr>
                      <td colSpan={DAY_NAMES.length + 1} className="py-6 text-center text-xs text-quiet">
                        No classes scheduled.
                      </td>
                    </tr>
                  ) : (
                    coreRows.map((row) => (
                      <tr key={row.start} className="h-16">
                        <td className="align-middle text-[10px] font-medium leading-tight text-quiet">
                          {row.start}
                          <br />
                          {row.end}
                        </td>
                        {DAY_NAMES.map((dayName, idx) => (
                          <td key={idx} className="h-16 align-middle">
                            {row.cells[idx]?.length ? (
                              <div className="flex h-full flex-col gap-1">
                                {row.cells[idx]!.map((cellSlot) => (
                                  <GridCell
                                    key={cellSlot.id}
                                    slot={cellSlot}
                                    onClick={editMode ? () => setActiveEdit({ mode: "edit", slot: cellSlot }) : undefined}
                                  />
                                ))}
                              </div>
                            ) : (
                              <EmptyCell
                                onClick={
                                  editMode
                                    ? () => setActiveEdit({ mode: "add", day: dayName, start: row.start, end: row.end })
                                    : undefined
                                }
                              />
                            )}
                          </td>
                        ))}
                      </tr>
                    ))
                  )}

                  {electiveRows.length > 0 && (
                    <>
                      <tr>
                        <td colSpan={DAY_NAMES.length + 1} className="pt-2">
                          <div className="rounded-lg bg-indigo-50 py-1 text-center text-[10px] font-semibold uppercase tracking-wide text-indigo-700">
                            Elective
                          </div>
                        </td>
                      </tr>
                      {electiveRows.map((row) => (
                        <tr key={row.start} className="h-16">
                          <td className="align-middle text-[10px] font-medium leading-tight text-quiet">
                            {row.start}
                            <br />
                            {row.end}
                          </td>
                          {DAY_NAMES.map((dayName, idx) => (
                            <td key={idx} className="h-16 align-middle">
                              {row.cells[idx]?.length ? (
                                <div className="flex h-full flex-col gap-1">
                                  {row.cells[idx]!.map((cellSlot) => (
                                    <GridCell
                                      key={cellSlot.id}
                                      slot={cellSlot}
                                      onClick={editMode ? () => setActiveEdit({ mode: "edit", slot: cellSlot }) : undefined}
                                    />
                                  ))}
                                </div>
                              ) : (
                                <EmptyCell
                                  onClick={
                                    editMode
                                      ? () => setActiveEdit({ mode: "add", day: dayName, start: row.start, end: row.end })
                                      : undefined
                                  }
                                />
                              )}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </>
                  )}

                  {labRows.length > 0 && (
                    <>
                      <tr>
                        <td colSpan={DAY_NAMES.length + 1} className="pt-2">
                          <div className="rounded-lg bg-emerald-50 py-1 text-center text-[10px] font-semibold uppercase tracking-wide text-emerald-600">
                            Lab / Tutorial
                          </div>
                        </td>
                      </tr>
                      {labRows.map((row) => (
                        <tr key={row.start} className="h-16">
                          <td className="align-middle text-[10px] font-medium leading-tight text-quiet">
                            {row.start}
                            <br />
                            {row.end}
                          </td>
                          {DAY_NAMES.map((dayName, idx) => (
                            <td key={idx} className="h-16 align-middle">
                              {row.cells[idx]?.length ? (
                                <div className="flex h-full flex-col gap-1">
                                  {row.cells[idx]!.map((cellSlot) => (
                                    <GridCell
                                      key={cellSlot.id}
                                      slot={cellSlot}
                                      onClick={editMode ? () => setActiveEdit({ mode: "edit", slot: cellSlot }) : undefined}
                                    />
                                  ))}
                                </div>
                              ) : (
                                <EmptyCell
                                  onClick={
                                    editMode
                                      ? () => setActiveEdit({ mode: "add", day: dayName, start: row.start, end: row.end })
                                      : undefined
                                  }
                                />
                              )}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </>
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}

        {activeEdit && (
          <TimetableEditModal
            mode={activeEdit.mode}
            slot={activeEdit.mode === "edit" ? activeEdit.slot : undefined}
            defaultDay={activeEdit.mode === "add" ? activeEdit.day : undefined}
            defaultStart={activeEdit.mode === "add" ? activeEdit.start : undefined}
            defaultEnd={activeEdit.mode === "add" ? activeEdit.end : undefined}
            onClose={() => setActiveEdit(null)}
            onSaved={handleSaved}
            onUndone={() => void refetch()}
          />
        )}
      </div>
    </div>
  )
}
