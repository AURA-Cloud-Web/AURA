"use client"

import { useState } from "react"
import { ExternalLink, Loader2, MapPin, Video } from "lucide-react"
import type { CalendarActionData, CalendarPlanDecision } from "@/lib/chat-types"
import { StatusPill, type StatusTone } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { inputClass, labelClass } from "@/components/ui/fields"
import { humanize, shortDay } from "@/lib/labels"

interface BookingConfirmationCardProps {
  action: CalendarActionData
  onDecision?: (decision: CalendarPlanDecision) => void
  onPromptAction?: (text: string) => void
}

const BOOKING_STATUS_META: Record<string, { label: string; tone: StatusTone }> = {
  proposed: { label: "Appointment proposal", tone: "blue" },
  pending: { label: "Waiting for your calendar", tone: "blue" },
  pending_confirmation: { label: "Waiting for an answer", tone: "warning" },
  confirmed: { label: "Confirmed", tone: "success" },
  rescheduled: { label: "Moved", tone: "warning" },
  completed: { label: "Done", tone: "success" },
  cancelled: { label: "Cancelled", tone: "neutral" },
  expired: { label: "Expired", tone: "neutral" },
  failed: { label: "Could not add it to the calendar", tone: "error" },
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

  return (
    <div className="mt-3 rounded-2xl border border-border bg-card p-4 animate-in fade-in slide-in-from-bottom-1 duration-300">
      <StatusPill tone={meta.tone}>{meta.label}</StatusPill>

      {action.event_title ? (
        <p className="mt-2.5 text-base font-semibold text-foreground">{action.event_title}</p>
      ) : null}
      {action.description ? (
        <p className="mt-0.5 text-sm text-aura-slate">{action.description}</p>
      ) : null}
      {(action.date || action.time) ? (
        <p className="mt-1 text-sm font-medium tabular-nums text-foreground">
          {[
            action.date ? shortDay(action.date) : null,
            action.time,
            action.duration_minutes ? `${action.duration_minutes} minutes` : null,
          ].filter(Boolean).join(", ")}
        </p>
      ) : null}
      {action.faculty_name ? (
        <p className="mt-1 text-sm text-aura-slate">With {action.faculty_name}</p>
      ) : null}
      {action.location ? (
        <p className="mt-1 flex items-center gap-1.5 text-sm text-aura-slate">
          <MapPin className="size-3.5 shrink-0" aria-hidden="true" /> {action.location}
        </p>
      ) : null}
      {action.meeting_link ? (
        <a href={action.meeting_link} target="_blank" rel="noopener noreferrer" className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-aura-cobalt hover:underline">
          <Video className="size-3.5" /> Meeting link
        </a>
      ) : null}

      {action.participants && action.participants.length > 0 ? (
        <ul className="mt-2.5 flex flex-wrap gap-1.5">
          {action.participants.map((p, idx) => (
            <li key={p.erp_id ?? p.participant_erp_id ?? p.email ?? p.participant_email ?? idx}>
              <StatusPill tone="neutral">
                {p.name ?? p.display_name ?? p.full_name ?? p.email ?? p.participant_email ?? p.erp_id ?? p.participant_erp_id}
                {p.rsvp_status ? `: ${humanize(p.rsvp_status).toLowerCase()}` : ""}
              </StatusPill>
            </li>
          ))}
        </ul>
      ) : action.attendees && action.attendees.length > 0 ? (
        <p className="mt-1 text-sm text-aura-slate">With {action.attendees.join(", ")}</p>
      ) : null}

      {action.completeness && action.completeness !== "complete" ? (
        <p className="mt-2 text-xs text-amber-800">
          Some calendars could not be checked ({action.completeness.replace(/_/g, " ")}).
        </p>
      ) : null}

      {action.calendar_link ? (
        <a
          href={action.calendar_link}
          target="_blank"
          rel="noopener noreferrer"
          className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-aura-cobalt transition-colors hover:underline"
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
          className="mt-4 grid grid-cols-2 gap-3 border-t border-border pt-4"
        >
          <label>
            <span className={labelClass}>New date</span>
            <input type="date" value={newDate} onChange={(e) => setNewDate(e.target.value)} className={inputClass} />
          </label>
          <label>
            <span className={labelClass}>New time</span>
            <input type="time" value={newTime} onChange={(e) => setNewTime(e.target.value)} className={inputClass} />
          </label>
          <label className="col-span-2">
            <span className={labelClass}>Reason (optional)</span>
            <input type="text" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} className={inputClass} />
          </label>
          <Button type="submit" className="col-span-2 sm:justify-self-end" disabled={isSubmitting || !newDate || !newTime}>
            Move it
          </Button>
        </form>
      ) : null}

      {canInteract ? (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {canConfirmStatus ? (
            <Button disabled={isSubmitting} onClick={() => dispatchAction("confirm")}>
              {isSubmitting ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
              Confirm
            </Button>
          ) : null}
          <Button variant="outline" disabled={isSubmitting} onClick={() => setRescheduleOpen((v) => !v)} aria-expanded={rescheduleOpen}>
            Reschedule
          </Button>
          <Button variant="destructive" disabled={isSubmitting} onClick={() => dispatchAction("cancel")}>
            Cancel
          </Button>
        </div>
      ) : null}
    </div>
  )
}
