"use client"

import { useEffect, useRef, useState } from "react"
import { Check, Loader2 } from "lucide-react"
import type { CalendarActionData } from "@/lib/chat-types"
import { Button } from "@/components/ui/button"

interface CalendarConfirmationCardProps {
  action: CalendarActionData
  onConfirm?: () => void
}

type ConfirmationState = "idle" | "confirming" | "confirmed" | "cancelled"

export function CalendarConfirmationCard({
  action,
  onConfirm,
}: CalendarConfirmationCardProps) {
  const [state, setState] = useState<ConfirmationState>("idle")
  const settleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (settleTimerRef.current) clearTimeout(settleTimerRef.current)
    }
  }, [])

  const isRemoval = action.action === "unsync_timetable"
  const isTimetableEdit = action.provider === "aura_timetable" && action.action === "edit_timetable"
  const expired = state === "idle" && !onConfirm

  const handleConfirm = () => {
    if (!onConfirm || state !== "idle") return
    setState("confirming")
    onConfirm()
    settleTimerRef.current = setTimeout(() => setState("confirmed"), 650)
  }

  return (
    <div className="mt-3 rounded-2xl border border-border bg-card p-4 animate-in fade-in slide-in-from-bottom-1 duration-300">
      <p className="text-base font-semibold text-foreground">
        {isTimetableEdit
          ? "Change your timetable?"
          : isRemoval
            ? "Remove your classes from Google Calendar?"
            : "Add your classes to Google Calendar?"}
      </p>
      <p className="mt-1 text-pretty text-sm text-aura-slate">
        {isTimetableEdit
          ? "The change shown above will be made in your own timetable."
          : isRemoval
            ? "Every class AURA added will be removed. Your other events stay."
            : `${action.event_count ?? "Your"} weekly classes will be added or updated.`}
      </p>

      {state === "confirmed" ? (
        <p role="status" className="mt-3 inline-flex items-center gap-1.5 text-sm font-medium text-emerald-700 animate-in fade-in duration-300">
          <Check className="size-4" aria-hidden="true" />
          Confirmed, {isTimetableEdit ? "changing your timetable." : isRemoval ? "removing the classes." : "syncing your timetable."}
        </p>
      ) : state === "cancelled" ? (
        <p role="status" className="mt-3 text-sm text-quiet animate-in fade-in duration-300">Cancelled. Nothing was changed.</p>
      ) : expired ? (
        <p className="mt-2 text-sm text-quiet">This question is already answered.</p>
      ) : (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button
            onClick={handleConfirm}
            disabled={state === "confirming"}
            className={isRemoval ? "bg-red-600 text-white hover:bg-red-700" : undefined}
          >
            {state === "confirming" ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
            {state === "confirming" ? "Confirming…" : "Confirm"}
          </Button>
          <Button variant="outline" onClick={() => setState("cancelled")} disabled={state === "confirming"}>
            Cancel
          </Button>
        </div>
      )}
    </div>
  )
}
