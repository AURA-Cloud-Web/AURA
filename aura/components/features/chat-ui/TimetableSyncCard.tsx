"use client"

import { AlertTriangle, CalendarCheck, Check, Loader2 } from "lucide-react"

import { useCalendarSyncStatus } from "@/hooks/use-calendar-sync-status"

interface TimetableSyncCardProps {
  eventCount?: number
  active?: boolean
}

export function TimetableSyncCard({ eventCount, active = true }: TimetableSyncCardProps) {
  const status = useCalendarSyncStatus(active)

  if (status.state === "completed") {
    return (
      <div className="mt-3 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 animate-in fade-in slide-in-from-bottom-1 duration-300">
        <div className="flex items-start gap-2.5">
          <Check className="mt-0.5 size-4 shrink-0 text-emerald-600" />
          <div>
            <p className="text-sm font-semibold text-foreground">Timetable synced</p>
            <p className="mt-0.5 text-xs text-aura-slate">
              {active
                ? `${status.created} created · ${status.updated} updated · ${status.removed} removed`
                : eventCount
                  ? `${eventCount} recurring class events were queued for Google Calendar.`
                  : "Your recurring class events were synced to Google Calendar."}
            </p>
            {active && status.hasWarnings ? (
              <p className="mt-1 text-xs font-medium text-amber-700">
                Some events need another sync attempt.
              </p>
            ) : null}
          </div>
        </div>
      </div>
    )
  }

  if (status.state === "failed") {
    return (
      <div className="mt-3 rounded-2xl border border-red-200 bg-red-50/80 p-4 animate-in fade-in slide-in-from-bottom-1 duration-300">
        <div className="flex items-start gap-2.5">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" />
          <div>
            <p className="text-sm font-semibold text-foreground">Calendar sync couldn&apos;t finish</p>
            <p className="mt-0.5 text-xs text-aura-slate">Please try syncing again.</p>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div
      role="status"
      className="mt-3 rounded-2xl border border-blue-200 bg-aura-surface-subtle p-4 animate-in fade-in slide-in-from-bottom-1 duration-300"
    >
      <div className="flex items-start gap-2.5">
        <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin text-aura-cobalt" />
        <div>
          <p className="text-sm font-semibold text-foreground">
            {status.phase === "queued" ? "Queued for calendar sync…" : "Syncing timetable…"}
          </p>
          <p className="mt-0.5 text-xs text-aura-slate">
            {eventCount
              ? `Adding ${eventCount} recurring class events to Google Calendar.`
              : "Adding your recurring class events to Google Calendar."}
          </p>
          <p className="mt-1 inline-flex items-center gap-1 text-xs text-quiet">
            <CalendarCheck className="size-3 text-aura-cobalt" /> You can keep chatting while this finishes.
          </p>
        </div>
      </div>
    </div>
  )
}
