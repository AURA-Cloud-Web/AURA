"use client"

import { Button } from "@/components/ui/button"

interface TimetableSyncConfirmationCardProps {
  eventCount?: number
  onConfirm?: () => void
}

export function TimetableSyncConfirmationCard({
  eventCount,
  onConfirm,
}: TimetableSyncConfirmationCardProps) {
  return (
    <div className="mt-3 rounded-2xl border border-border bg-card p-4 animate-in fade-in slide-in-from-bottom-1 duration-300">
      <p className="text-base font-semibold text-foreground">Add your classes to Google Calendar?</p>
      <p className="mt-1 text-pretty text-sm text-aura-slate">
        {eventCount ?? "Your"} weekly classes will be added or updated, with reminders until the semester ends.
      </p>
      {onConfirm ? (
        <Button className="mt-3" onClick={onConfirm}>Confirm and sync</Button>
      ) : (
        <p className="mt-2 text-sm text-quiet">This question is already answered.</p>
      )}
    </div>
  )
}
