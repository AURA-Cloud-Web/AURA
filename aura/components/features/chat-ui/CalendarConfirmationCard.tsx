"use client"

import { useEffect, useRef, useState } from "react"
import { CalendarCheck, CalendarX2, Check, Loader2 } from "lucide-react"
import { cn } from "@/lib/utils"
import type { CalendarActionData } from "@/lib/chat-types"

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

  const Icon = isRemoval ? CalendarX2 : CalendarCheck

  return (
    <div
      className={cn(
        "mt-3 rounded-2xl border p-4 shadow-2xs animate-in fade-in slide-in-from-bottom-1 duration-300",
        isRemoval
          ? "border-red-200 bg-red-50/70"
          : "border-blue-200 bg-[#f6f9ff]",
      )}
    >
      <div className="flex items-start gap-2.5">
        <Icon
          className={cn(
            "mt-0.5 size-4 shrink-0",
            isRemoval ? "text-red-600" : "text-[#2563eb]",
          )}
        />
        <div className="min-w-0 flex-1">
          <p
            className={cn(
              "mb-1 text-xs font-semibold",
              isRemoval ? "text-red-700" : "text-[#1d4ed8]",
            )}
          >
            {isTimetableEdit
              ? "Apply timetable change?"
              : isRemoval
                ? "Remove synced timetable events?"
                : "Sync timetable to Google Calendar?"}
          </p>
          <p className="text-sm text-[#243656]">
            {isTimetableEdit
              ? "The change shown above will be applied to your personal timetable."
              : isRemoval
                ? "Every class event AURA added will be removed from your Google Calendar."
                : action.event_count
                  ? `${action.event_count} recurring weekly class events will be created or updated.`
                  : "Your recurring weekly class events will be created or updated."}
          </p>

          {state === "confirmed" ? (
            <p
              role="status"
              className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-700 animate-in fade-in zoom-in-95 duration-300"
            >
              <Check className="size-3.5" />
              Confirmed — {isTimetableEdit ? "applying the timetable change." : isRemoval ? "clearing the events." : "syncing your timetable."}
            </p>
          ) : state === "cancelled" ? (
            <p role="status" className="mt-3 text-xs text-[#64748b] animate-in fade-in duration-300">
              Cancelled — nothing was changed.
            </p>
          ) : expired ? (
            <p className="mt-2 text-xs text-[#64748b]">
              This confirmation is no longer pending.
            </p>
          ) : (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handleConfirm}
                disabled={state === "confirming"}
                className={cn(
                  "inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold text-white shadow-xs transition-all duration-150",
                  isRemoval ? "bg-red-600 hover:bg-red-700" : "bg-[#2563eb] hover:bg-[#1d4ed8]",
                  "active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563eb]/40",
                  state === "confirming" && "scale-[0.98] opacity-75",
                )}
              >
                {state === "confirming" ? (
                  <>
                    <Loader2 className="size-4 animate-spin" />
                    Confirming…
                  </>
                ) : (
                  <>
                    <Icon className="size-4" />
                    Confirm
                  </>
                )}
              </button>
              <button
                type="button"
                onClick={() => setState("cancelled")}
                disabled={state === "confirming"}
                className="inline-flex items-center rounded-xl border border-[#dce6f7] bg-white px-4 py-2 text-sm font-medium text-[#3b527a] transition-colors hover:border-[#bfd3f4] hover:bg-[#f4f8ff] hover:text-[#0b1b3b] active:scale-[0.98] disabled:opacity-50"
              >
                Cancel
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
