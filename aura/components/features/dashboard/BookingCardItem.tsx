"use client"

import { useState } from "react"
import { AlertTriangle, ChevronDown, ExternalLink, Loader2, MapPin, Users, Video } from "lucide-react"
import { DateTile, StatusPill, type StatusTone } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { inputClass } from "@/components/ui/fields"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { formatMoment } from "@/lib/format"
import { humanize, whenOf } from "@/lib/labels"
import { cn } from "@/lib/utils"
import type { AppointmentRecord, BookingAuditEntry } from "@/lib/chat-types"
import type { BookingLifecycleAction } from "@/hooks/use-calendar-bookings"

const STATUS_TONE: Record<string, StatusTone> = {
  proposed: "blue",
  pending_confirmation: "warning",
  confirmed: "success",
  rescheduled: "warning",
  cancelled: "error",
  completed: "neutral",
  failed: "error",
  expired: "neutral",
}

interface BookingCardItemProps {
  booking: AppointmentRecord
  busy: boolean
  onAction: (
    bookingId: string,
    action: BookingLifecycleAction,
    payload?: { revision?: number; reason?: string; start_at?: string; duration_minutes?: number },
  ) => Promise<boolean>
  onLoadAudit: (bookingId: string) => Promise<BookingAuditEntry[]>
}

export function BookingCardItem({ booking, busy, onAction, onLoadAudit }: BookingCardItemProps) {
  const [rescheduleOpen, setRescheduleOpen] = useState(false)
  const [rescheduleDate, setRescheduleDate] = useState(booking.date ?? booking.start_at.slice(0, 10))
  const [rescheduleTime, setRescheduleTime] = useState(booking.start_time ?? "14:00")
  const [reason, setReason] = useState("")
  const [auditOpen, setAuditOpen] = useState(false)
  const [auditItems, setAuditItems] = useState<BookingAuditEntry[]>([])
  const [auditFailed, setAuditFailed] = useState(false)
  const [loadingAudit, setLoadingAudit] = useState(false)

  const { show, clearEdited, field, error: fieldError } = useFieldErrors<"date" | "time">()

  const normStatus = booking.status.toLowerCase()
  const isTerminal = ["cancelled", "completed", "failed", "expired"].includes(normStatus)
  const can = (action: BookingLifecycleAction) => !isTerminal && (booking.actions?.includes(action) ?? action !== "decline")
  const canConfirm = (normStatus === "proposed" || normStatus === "pending_confirmation") && can("confirm")

  const when = whenOf(booking)

  const toggleAudit = async () => {
    const next = !auditOpen
    setAuditOpen(next)
    if (next && !loadingAudit && auditItems.length === 0) {
      setAuditFailed(false)
      setLoadingAudit(true)
      try {
        setAuditItems(await onLoadAudit(booking.booking_id))
      } catch {
        setAuditFailed(true)
      } finally {
        setLoadingAudit(false)
      }
    }
  }

  const handleReschedule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!show({
      date: !rescheduleDate ? "Pick a new date." : undefined,
      time: !rescheduleTime ? "Pick a new start time." : undefined,
    })) return
    const ok = await onAction(booking.booking_id, "reschedule", {
      revision: booking.revision,
      start_at: `${rescheduleDate}T${rescheduleTime}:00`,
      duration_minutes: booking.duration_minutes,
      reason: reason.trim() || undefined,
    })
    if (ok) {
      setRescheduleOpen(false)
      setReason("")
    }
  }

  return (
    <article className="flex gap-4 p-4 text-sm sm:p-5">
      <DateTile day={when.day} muted={isTerminal} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1.5">
          <h3 className="min-w-0 text-pretty text-base font-semibold leading-snug tracking-tight text-foreground">{booking.title}</h3>
          <StatusPill tone={STATUS_TONE[normStatus]} className="mt-0.5">{humanize(normStatus)}</StatusPill>
        </div>

        <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-aura-slate">
          <span className="font-medium tabular-nums text-foreground">
            {when.start} to {when.end}
          </span>
          {booking.location ? (
            <span className="inline-flex items-center gap-1.5">
              <MapPin className="size-3.5" aria-hidden="true" /> {booking.location}
            </span>
          ) : null}
          {booking.booking_type === "group_meeting" ? (
            <span className="inline-flex items-center gap-1.5">
              <Users className="size-3.5" aria-hidden="true" /> Group meeting
            </span>
          ) : null}
          {booking.meeting_link ? (
            <a href={booking.meeting_link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 font-medium text-aura-cobalt hover:underline">
              <Video className="size-3.5" aria-hidden="true" /> Join online
            </a>
          ) : null}
          {booking.calendar_link ? (
            <a href={booking.calendar_link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 font-medium text-aura-cobalt hover:underline">
              <ExternalLink className="size-3.5" aria-hidden="true" /> Open in Google Calendar
            </a>
          ) : null}
        </div>

        {booking.description ? <p className="mt-2 max-w-prose text-pretty text-aura-slate">{booking.description}</p> : null}

        {booking.participants.length > 0 ? (
          <p className="mt-2 text-aura-slate">
            With{" "}
            {booking.participants.map((p, index) => (
              <span key={p.erp_id}>
                {index > 0 ? ", " : ""}
                <span className="font-medium text-aura-navy-soft">{p.full_name ?? p.erp_id}</span>
                {p.rsvp_status ? ` (${humanize(p.rsvp_status).toLowerCase()})` : ""}
              </span>
            ))}
          </p>
        ) : null}

        {booking.warnings && booking.warnings.length > 0 ? (
          <div className="mt-3 space-y-1 rounded-lg bg-amber-50 px-3 py-2 text-amber-800">
            {booking.warnings.map((w, idx) => (
              <p key={idx} className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span>{w}</span>
              </p>
            ))}
          </div>
        ) : null}

        {rescheduleOpen && !isTerminal ? (
          <form noValidate onChange={clearEdited} onSubmit={(e) => void handleReschedule(e)} className="mt-3 grid grid-cols-1 gap-3 rounded-xl bg-muted p-4 sm:grid-cols-3">
            <div>
              <input {...field("date")} type="date" aria-label="New date" value={rescheduleDate} onChange={(e) => setRescheduleDate(e.target.value)} className={inputClass} />
              <FieldError {...fieldError("date")} />
            </div>
            <div>
              <input {...field("time")} type="time" aria-label="New start time" value={rescheduleTime} onChange={(e) => setRescheduleTime(e.target.value)} className={inputClass} />
              <FieldError {...fieldError("time")} />
            </div>
            <input type="text" aria-label="Reschedule reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (optional)" className={inputClass} />
            <div className="flex gap-2 sm:col-span-3">
              <Button type="submit" size="sm" disabled={busy}>Save new time</Button>
              <Button variant="ghost" size="sm" onClick={() => setRescheduleOpen(false)}>Close</Button>
            </div>
          </form>
        ) : null}

        <div className="-ml-1 mt-3 flex flex-wrap items-center gap-1.5">
          {canConfirm ? (
            <Button size="sm" className="ml-1" disabled={busy} onClick={() => void onAction(booking.booking_id, "confirm", { revision: booking.revision })}>
              {busy ? <Loader2 className="animate-spin" /> : null} Confirm
            </Button>
          ) : null}
          {can("reschedule") ? (
            <Button variant="outline" size="sm" className={canConfirm ? undefined : "ml-1"} disabled={busy} aria-expanded={rescheduleOpen} onClick={() => setRescheduleOpen((v) => !v)}>
              Reschedule
            </Button>
          ) : null}
          {can("cancel") ? (
            <Button variant="destructive" size="sm" disabled={busy} onClick={() => void onAction(booking.booking_id, "cancel", { revision: booking.revision })}>
              Cancel
            </Button>
          ) : null}
          {can("decline") ? (
            <Button variant="outline" size="sm" className={canConfirm ? undefined : "ml-1"} disabled={busy} onClick={() => void onAction(booking.booking_id, "decline")}>
              Decline
            </Button>
          ) : null}
          <Button variant="ghost" size="sm" onClick={() => void toggleAudit()} aria-expanded={auditOpen} className={isTerminal ? "-ml-2" : "ml-auto"}>
            History <ChevronDown className={cn("transition-transform", auditOpen && "rotate-180")} aria-hidden="true" />
          </Button>
        </div>

        {auditOpen ? (
          <div className="mt-2 rounded-xl bg-muted px-4 py-3">
            {loadingAudit ? (
              <p className="text-aura-slate">Loading history…</p>
            ) : auditFailed ? (
              <p role="alert">Could not load history. Close and reopen History to retry.</p>
            ) : auditItems.length === 0 ? (
              <p className="text-aura-slate">Nothing has changed yet.</p>
            ) : (
              <ul className="space-y-2">
                {auditItems.map((entry, idx) => (
                  <li key={entry.audit_id ?? idx} className="text-aura-navy-soft">
                    <span className="font-medium text-foreground">{humanize(entry.action)}</span>
                    {entry.reason ? `: ${entry.reason}` : ""}
                    {entry.created_at ? <span className="block text-xs text-quiet">{formatMoment(entry.created_at)}</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : null}
      </div>
    </article>
  )
}
