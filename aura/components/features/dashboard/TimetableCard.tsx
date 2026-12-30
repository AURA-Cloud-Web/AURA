"use client"

import { useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import Link from "next/link"
import { CalendarCheck2, Pencil, Plus, Settings2, Sparkles } from "lucide-react"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { useTimetable, type TimetableSlot } from "@/hooks/use-timetable"
import { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { TimetableSetupCard } from "@/components/features/dashboard/TimetableSetupCard"
import { TimetableEditModal } from "@/components/features/dashboard/TimetableEditModal"
import { TodayStrip } from "@/components/features/dashboard/TodayStrip"
import { WeekSchedule, type NewClass } from "@/components/features/dashboard/WeekSchedule"
import { ErrorNotice, StatusPill, Updating } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { campusNow, DAY_NAMES, isElective } from "@/lib/class-day"

export function TimetableCard() {
  const { data, loading, hasLoadedOnce, refreshing, error, refetch } = useTimetable()
  const router = useRouter()
  const { status: calendarStatus } = useGoogleCalendarSync()

  // AURA's chat reply links straight to the form.
  const linkedToSetup = useSearchParams().get("setup") === "timetable"
  const [showManualSetup, setShowManualSetup] = useState(linkedToSetup)
  const [editMode, setEditMode] = useState(false)
  const [activeEdit, setActiveEdit] = useState<{ slot: TimetableSlot } | { add: NewClass } | null>(null)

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
          if (linkedToSetup) router.replace("/dashboard", { scroll: false })
          void refetch()
        }}
      />
    )
  }

  const slots = data?.timetable ?? []
  const needsConfiguration = Boolean(data?.needs_configuration || data?.is_common)
  const today = DAY_NAMES[campusNow().day]

  return (
    <div className="space-y-4">
      {slots.length > 0 ? <TodayStrip slots={slots} /> : null}

      <section aria-label="My timetable" className="rounded-2xl border border-border bg-card p-4 sm:p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
          <div className="flex items-center gap-3">
            <h2 className="text-base font-semibold tracking-tight text-foreground">My timetable</h2>
            {refreshing ? <Updating /> : calendarStatus === "connected" ? (
              <StatusPill tone="success" className="max-sm:hidden">
                <CalendarCheck2 className="size-3" aria-hidden="true" /> In Google Calendar
              </StatusPill>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            {editMode ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setActiveEdit({ add: { day: today === "Saturday" || today === "Sunday" ? "Monday" : today } })}
              >
                <Plus aria-hidden="true" /> Add class
              </Button>
            ) : (
              <Button variant="outline" size="sm" onClick={() => setShowManualSetup(true)}>
                <Settings2 aria-hidden="true" /> Section and electives
              </Button>
            )}
            <Button variant={editMode ? "default" : "outline"} size="sm" onClick={() => setEditMode((on) => !on)}>
              {editMode ? null : <Pencil aria-hidden="true" />} {editMode ? "Done" : "Edit"}
            </Button>
          </div>
        </div>

        {editMode ? (
          <p className="mb-4 text-sm text-aura-slate">
            Tap a class to change or remove it, or an empty place to add one.
          </p>
        ) : null}

        {needsConfiguration && !loading && !error ? (
          <button
            type="button"
            onClick={() => setShowManualSetup(true)}
            className="mb-4 flex w-full items-start gap-2.5 rounded-xl bg-accent px-4 py-3 text-left text-sm font-medium text-accent-foreground transition-colors hover:bg-blue-100"
          >
            <Sparkles className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            {data?.is_common
              ? "Choose your section and electives to see your own classes."
              : "Your core schedule is set. Choose your electives to complete it."}
          </button>
        ) : null}

        {error ? (
          <ErrorNotice onRetry={() => void refetch()} className={data ? "mb-4" : undefined}>
            {data ? error : "Your timetable could not be loaded."}
          </ErrorNotice>
        ) : null}

        {error && !data ? null : (
          <>
            {slots.some(isElective) ? (
              <div className="mb-3 flex items-center gap-4 text-xs text-aura-slate">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-3 w-1 rounded-full bg-primary" aria-hidden="true" /> Core
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-3 w-1 rounded-full bg-quiet" aria-hidden="true" /> Elective
                </span>
              </div>
            ) : null}
            <WeekSchedule
              slots={slots}
              onEdit={editMode ? (slot) => setActiveEdit({ slot }) : undefined}
              onAdd={editMode ? (add) => setActiveEdit({ add }) : undefined}
            />
            {calendarStatus === "not_connected" && slots.length > 0 ? (
              <p className="mt-4 border-t border-border pt-4 text-sm text-aura-slate">
                Want reminders?{" "}
                <Link href="/settings/calendar" className="font-medium text-aura-cobalt underline underline-offset-2">
                  Connect Google Calendar
                </Link>{" "}
                and these classes appear there too.
              </p>
            ) : null}
          </>
        )}

        {activeEdit ? (
          <TimetableEditModal
            mode={"slot" in activeEdit ? "edit" : "add"}
            slot={"slot" in activeEdit ? activeEdit.slot : undefined}
            defaultDay={"add" in activeEdit ? activeEdit.add.day : undefined}
            defaultStart={"add" in activeEdit ? activeEdit.add.start : undefined}
            defaultEnd={"add" in activeEdit ? activeEdit.add.end : undefined}
            defaultSession={"add" in activeEdit ? activeEdit.add.session : undefined}
            onClose={() => setActiveEdit(null)}
            onSaved={() => {
              setActiveEdit(null)
              void refetch()
            }}
            onUndone={() => void refetch()}
          />
        ) : null}
      </section>
    </div>
  )
}
