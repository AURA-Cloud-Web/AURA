"use client"

import { useState } from "react"
import {
  AlertTriangle,
  CalendarCheck,
  CalendarClock,
  CalendarX2,
  Check,
  CheckCircle2,
  ExternalLink,
  Loader2,
  MapPin,
  Users,
  Video,
  XCircle,
} from "lucide-react"
import { cn } from "@/lib/utils"
import type { CalendarActionData, CalendarPlanDecision } from "@/lib/chat-types"

interface BookingConfirmationCardProps {
  action: CalendarActionData
  onDecision?: (decision: CalendarPlanDecision) => void
  onPromptAction?: (text: string) => void
}

const BOOKING_STATUS_META: Record<string, { label: string; border: string; text: string }> = {
  proposed: { label: "Appointment proposal", border: "border-aura-sky/25 bg-aura-sky/5", text: "text-aura-sky" },
  pending: { label: "Calendar event pending", border: "border-theme-yellow/20 bg-theme-yellow/5", text: "text-theme-yellow" },
  pending_confirmation: { label: "Pending confirmation", border: "border-theme-yellow/25 bg-theme-yellow/5", text: "text-theme-yellow" },
  confirmed: { label: "Calendar event confirmed", border: "border-green-500/25 bg-green-500/5", text: "text-green-400" },
  rescheduled: { label: "Booking rescheduled", border: "border-amber-500/25 bg-amber-500/5", text: "text-amber-300" },
  completed: { label: "Booking completed", border: "border-green-500/25 bg-green-500/5", text: "text-green-400" },
  cancelled: { label: "Booking cancelled", border: "border-theme-gray-light bg-theme-gray/50", text: "text-neutral-400" },
  expired: { label: "Proposal expired", border: "border-theme-gray-light bg-theme-gray/50", text: "text-neutral-400" },
  failed: { label: "Calendar event could not be created", border: "border-theme-red/20 bg-theme-red/5", text: "text-theme-red" },
}

function buildRescheduleRange(dateStr: string, timeStr: string, durationMinutes?: number | null): { startAt: string; endAt: string } | null {
  if (!dateStr || !timeStr) return null
  const start = new Date(`${dateStr}T${timeStr}:00`)
  if (Number.isNaN(start.getTime())) return null
  const duration = durationMinutes && durationMinutes > 0 ? durationMinutes : 30
  const end = new Date(start.getTime() + duration * 60_000)
  const pad = (n: number) => String(n).padStart(2, "0")
  const fmt = (d: Date) =>
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`
  return { startAt: fmt(start), endAt: fmt(end) }
}

export function BookingConfirmationCard({
  action,
  onDecision,
  onPromptAction,
}: BookingConfirmationCardProps) {
  const rawStatus = (action.booking_status ?? action.status ?? "pending").toLowerCase()
  const meta = BOOKING_STATUS_META[rawStatus] ?? BOOKING_STATUS_META.pending
  const isFailed = rawStatus === "failed"
  const isCancelled = rawStatus === "cancelled" || rawStatus === "expired"
  const isConfirmed = rawStatus === "confirmed" || rawStatus === "completed" || rawStatus === "rescheduled"
  const canConfirmStatus = rawStatus === "proposed" || rawStatus === "pending" || rawStatus === "pending_confirmation"
  const canLifecycleAct = !isFailed && !isCancelled && rawStatus !== "completed"

  const actionKey = `${action.task_id ?? action.booking_id ?? "booking"}:${action.plan_revision ?? action.booking_revision ?? 0}`
  const [submittedKey, setSubmittedKey] = useState<string | null>(null)
  const [rescheduleOpen, setRescheduleOpen] = useState(false)
  const [newDate, setNewDate] = useState(action.date ?? "")
  const [newTime, setNewTime] = useState("")
  const [note, setNote] = useState("")

  const hasTaskBinding = Boolean(action.task_id) && typeof action.plan_revision === "number"
  const canUseDecision = Boolean(onDecision) && (hasTaskBinding || Boolean(action.booking_id))
  const canInteract = canLifecycleAct && (canUseDecision || Boolean(onPromptAction && action.booking_id))
  const isSubmitting = submittedKey !== null && submittedKey === actionKey

  const dispatchAction = (
    decision: "confirm" | "reschedule" | "cancel",
    extra?: { startAt?: string; endAt?: string; reason?: string; note?: string },
  ) => {
    if (isSubmitting) return
    if (onDecision && (hasTaskBinding || action.booking_id)) {
      setSubmittedKey(actionKey)
      setRescheduleOpen(false)
      onDecision({
        ...(action.task_id ? { taskId: action.task_id } : {}),
        ...(typeof action.plan_revision === "number" ? { planRevision: action.plan_revision } : {}),
        ...(action.plan_hash ? { planHash: action.plan_hash } : {}),
        decision,
        ...(action.booking_id ? { bookingId: action.booking_id } : {}),
        ...(typeof action.booking_revision === "number" ? { bookingRevision: action.booking_revision } : {}),
        ...extra,
      })
      return
    }
    if (onPromptAction && action.booking_id) {
      setSubmittedKey(actionKey)
      setRescheduleOpen(false)
      const promptText =
        decision === "confirm"
          ? `Confirm booking ${action.booking_id}`
          : decision === "cancel"
            ? `Cancel booking ${action.booking_id}${extra?.reason ? `: ${extra.reason}` : ""}`
            : `Reschedule booking ${action.booking_id}${extra?.startAt ? ` to ${extra.startAt}` : ""}${extra?.reason ? ` (${extra.reason})` : ""}`
      onPromptAction(promptText)
    }
  }

  const Icon = isFailed ? XCircle : isCancelled ? CalendarX2 : isConfirmed ? CheckCircle2 : CalendarCheck

  return (
    <div className={cn("mt-3 rounded-xl border p-4 animate-in fade-in slide-in-from-bottom-1 duration-300", meta.border)}>
      <div className="flex items-start gap-2.5">
        <Icon className={cn("mt-0.5 size-4 shrink-0", meta.text)} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className={cn("text-xs font-semibold", meta.text)}>{meta.label}</p>
            {action.booking_id ? (
              <span className="font-mono text-[10px] text-neutral-500">#{action.booking_id}</span>
            ) : null}
          </div>

          {action.event_title ? (
            <p className="mt-1 text-sm font-medium text-neutral-100">{action.event_title}</p>
          ) : null}
          {action.description ? (
            <p className="mt-0.5 text-xs text-neutral-400">{action.description}</p>
          ) : null}
          {(action.date || action.time) ? (
            <p className="mt-1.5 flex items-center gap-1.5 text-xs text-neutral-300">
              <CalendarCheck className="size-3.5 shrink-0 text-theme-yellow" />
              {[action.date, action.time, action.duration_minutes ? `${action.duration_minutes}m` : null].filter(Boolean).join(" · ")}
            </p>
          ) : null}
          {action.faculty_name ? (
            <p className="mt-1 text-xs text-neutral-400">Faculty: {action.faculty_name}</p>
          ) : null}
          {action.location ? (
            <p className="mt-1 flex items-center gap-1.5 text-xs text-neutral-400">
              <MapPin className="size-3 shrink-0" /> {action.location}
            </p>
          ) : null}
          {action.meeting_link ? (
            <a href={action.meeting_link} target="_blank" rel="noopener noreferrer" className="mt-1 inline-flex items-center gap-1 text-xs text-theme-yellow hover:underline">
              <Video className="size-3.5" /> Meeting link
            </a>
          ) : null}

          {action.participants && action.participants.length > 0 ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <Users className="size-3.5 text-neutral-500" />
              {action.participants.map((p, idx) => (
                <span key={p.erp_id ?? p.participant_erp_id ?? p.email ?? p.participant_email ?? idx} className="rounded-full border border-theme-gray-light bg-theme-black/35 px-2 py-0.5 text-[10px] text-neutral-300">
                  {p.name ?? p.display_name ?? p.full_name ?? p.email ?? p.participant_email ?? p.erp_id ?? p.participant_erp_id}
                  {p.rsvp_status ? ` · ${p.rsvp_status}` : ""}
                </span>
              ))}
            </div>
          ) : action.attendees && action.attendees.length > 0 ? (
            <p className="mt-1 text-xs text-neutral-500">With: {action.attendees.join(", ")}</p>
          ) : null}

          {action.completeness && action.completeness !== "complete" ? (
            <p className="mt-2 flex items-center gap-1.5 text-[11px] text-amber-300">
              <AlertTriangle className="size-3.5 shrink-0" />
              Availability data: {action.completeness.replace(/_/g, " ")}
            </p>
          ) : null}

          {action.calendar_link ? (
            <a
              href={action.calendar_link}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-2 inline-flex items-center gap-1 text-xs text-theme-yellow transition-colors hover:underline"
            >
              View in Google Calendar <ExternalLink className="size-3" />
            </a>
          ) : null}

          {rescheduleOpen && canInteract ? (
            <form
              onSubmit={(e) => {
                e.preventDefault()
                const range = buildRescheduleRange(newDate, newTime, action.duration_minutes)
                if (!range) return
                const reason = note.trim() || undefined
                dispatchAction("reschedule", {
                  startAt: range.startAt,
                  endAt: range.endAt,
                  ...(reason ? { reason, note: reason } : {}),
                })
              }}
              className="mt-3 flex flex-wrap items-center gap-2"
            >
              <input type="date" aria-label="Reschedule date" value={newDate} onChange={(e) => setNewDate(e.target.value)} className="rounded-lg border border-theme-gray-light bg-theme-black/50 px-2 py-1 text-xs text-neutral-100" />
              <input type="time" aria-label="Reschedule time" value={newTime} onChange={(e) => setNewTime(e.target.value)} className="rounded-lg border border-theme-gray-light bg-theme-black/50 px-2 py-1 text-xs text-neutral-100" />
              <input type="text" aria-label="Reschedule note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="Reason (optional)…" className="min-w-[140px] flex-1 rounded-lg border border-theme-gray-light bg-theme-black/50 px-2.5 py-1 text-xs text-neutral-100 placeholder:text-neutral-500" />
              <button type="submit" disabled={isSubmitting || !newDate || !newTime} className="rounded-lg bg-theme-yellow px-3 py-1 text-xs font-semibold text-black disabled:opacity-50">
                Apply Reschedule
              </button>
            </form>
          ) : null}

          {canInteract ? (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {canConfirmStatus ? (
                <button
                  type="button"
                  disabled={isSubmitting}
                  onClick={() => dispatchAction("confirm")}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow px-3.5 py-1.5 text-xs font-bold text-black hover:opacity-90 disabled:opacity-60"
                >
                  {isSubmitting ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
                  Confirm
                </button>
              ) : null}
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => setRescheduleOpen((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-theme-gray-light px-3 py-1.5 text-xs font-medium text-neutral-200 hover:bg-theme-gray-light disabled:opacity-50"
              >
                <CalendarClock className="size-3.5" />
                Reschedule
              </button>
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => dispatchAction("cancel")}
                className="inline-flex items-center gap-1.5 rounded-xl border border-theme-red/30 px-3 py-1.5 text-xs font-medium text-theme-red hover:bg-theme-red/10 disabled:opacity-50"
              >
                <CalendarX2 className="size-3.5" />
                Cancel
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  )
}
