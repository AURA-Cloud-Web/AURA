"use client"

import { CalendarCheck } from "lucide-react"

interface TimetableSyncConfirmationCardProps {
  eventCount?: number
  onConfirm?: () => void
}

export function TimetableSyncConfirmationCard({
  eventCount,
  onConfirm,
}: TimetableSyncConfirmationCardProps) {
  return (
    <div className="mt-3 rounded-2xl border border-blue-200 bg-aura-surface-subtle p-4 shadow-2xs animate-in fade-in slide-in-from-bottom-1 duration-300">
      <div className="flex items-start gap-2.5">
        <CalendarCheck className="mt-0.5 size-4 shrink-0 text-aura-cobalt" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-foreground">
            Sync timetable to Google Calendar?
          </p>
          <p className="mt-1 text-xs leading-relaxed text-aura-slate">
            This will create or update {eventCount ?? "your"} recurring weekly class events,
            with popup reminders through the end of the semester.
          </p>
          {onConfirm ? (
            <button
              type="button"
              onClick={onConfirm}
              className="mt-3 inline-flex items-center gap-2 rounded-xl bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/40"
            >
              <CalendarCheck className="size-4" />
              Confirm &amp; sync
            </button>
          ) : (
            <p className="mt-2 text-xs text-quiet">Confirmation is no longer pending.</p>
          )}
        </div>
      </div>
    </div>
  )
}
