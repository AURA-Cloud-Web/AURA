"use client"

import { useState } from "react"
import {
  AlertTriangle,
  CalendarCheck,
  CalendarClock,
  Check,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  History,
  Loader2,
  MapPin,
  Users,
  Video,
  XCircle,
} from "lucide-react"
import { cn } from "@/lib/utils"
import type { AppointmentRecord, BookingAuditEntry } from "@/lib/chat-types"
import type { BookingLifecycleAction } from "@/hooks/use-calendar-bookings"

const STATUS_BADGE: Record<string, string> = {
  proposed: "border-sky-200 bg-sky-50 text-sky-700",
  pending_confirmation: "border-[#93c5fd] bg-[#eff6ff] text-[#2563eb]",
  confirmed: "border-emerald-200 bg-emerald-50 text-emerald-700",
  rescheduled: "border-amber-200 bg-amber-50 text-amber-800",
  cancelled: "border-red-200 bg-red-50 text-red-600",
  completed: "border-neutral-500/30 bg-[#e2eaf8]/30 text-[#243656]",
  failed: "border-red-300 bg-red-50 text-red-700",
  expired: "border-neutral-600/40 bg-[#e2eaf8]/30 text-[#566a8f]",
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
  const [loadingAudit, setLoadingAudit] = useState(false)

  const normStatus = booking.status.toLowerCase()
  const isTerminal = ["cancelled", "completed", "failed", "expired"].includes(normStatus)
  const canConfirm = normStatus === "proposed" || normStatus === "pending_confirmation"

  const toggleAudit = async () => {
    const next = !auditOpen
    setAuditOpen(next)
    if (next && auditItems.length === 0) {
      setLoadingAudit(true)
      try {
        setAuditItems(await onLoadAudit(booking.booking_id))
      } finally {
        setLoadingAudit(false)
      }
    }
  }

  const handleReschedule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!rescheduleDate || !rescheduleTime) return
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
    <article className="rounded-2xl border border-[#dce6f7] bg-white/75 p-4 text-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-sm font-semibold text-[#0b1b3b]">{booking.title}</h4>
            <span className={cn("rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase", STATUS_BADGE[normStatus] ?? STATUS_BADGE.proposed)}>
              {normStatus.replace(/_/g, " ")}
            </span>
            <span className="rounded-full border border-[#dce6f7] bg-[#f8fbff] px-2 py-0.5 text-[10px] text-[#566a8f]">
              {booking.booking_type === "group_meeting" ? "Group Meeting" : "Faculty Appointment"}
            </span>
          </div>
          {booking.description ? <p className="mt-1 text-[#566a8f]">{booking.description}</p> : null}
        </div>
        <span className="font-mono text-[11px] text-[#566a8f]">Rev {booking.revision}</span>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-3 text-[#243656]">
        <span className="inline-flex items-center gap-1">
          <CalendarCheck className="size-3.5 text-[#2563eb]" />
          {booking.date ?? booking.start_at.slice(0, 10)} · {booking.start_time ?? booking.start_at.slice(11, 16)}–{booking.end_time ?? booking.end_at.slice(11, 16)} ({booking.duration_minutes}m)
        </span>
        {booking.location ? (
          <span className="inline-flex items-center gap-1 text-[#566a8f]">
            <MapPin className="size-3.5" /> {booking.location}
          </span>
        ) : null}
        {booking.meeting_link ? (
          <a href={booking.meeting_link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-[#2563eb] hover:underline">
            <Video className="size-3.5" /> Join Link
          </a>
        ) : null}
        {booking.calendar_link ? (
          <a href={booking.calendar_link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-[#2563eb] hover:underline">
            <ExternalLink className="size-3" /> Google Calendar
          </a>
        ) : null}
      </div>

      {booking.participants.length > 0 ? (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          <Users className="size-3.5 text-[#566a8f]" />
          {booking.participants.map((p) => (
            <span key={p.erp_id} className="rounded-full border border-[#dce6f7] bg-[#f8fbff] px-2 py-0.5 text-[11px] text-[#243656]">
              {p.full_name ?? p.erp_id}
              {p.rsvp_status ? ` · ${p.rsvp_status}` : ""}
            </span>
          ))}
        </div>
      ) : null}

      {booking.warnings && booking.warnings.length > 0 ? (
        <div className="mt-2.5 rounded-lg border border-amber-200 bg-amber-50 p-2 text-amber-800">
          {booking.warnings.map((w, idx) => (
            <p key={idx} className="flex items-start gap-1.5">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              <span>{w}</span>
            </p>
          ))}
        </div>
      ) : null}

      {rescheduleOpen && !isTerminal ? (
        <form onSubmit={(e) => void handleReschedule(e)} className="mt-3 grid grid-cols-1 gap-2 rounded-xl border border-[#dce6f7] bg-[#f8fbff] p-3 sm:grid-cols-3">
          <input type="date" aria-label="New date" value={rescheduleDate} onChange={(e) => setRescheduleDate(e.target.value)} className="rounded-lg border border-[#dce6f7] bg-[#f8fbff] px-2.5 py-1.5 text-[#0b1b3b]" />
          <input type="time" aria-label="New start time" value={rescheduleTime} onChange={(e) => setRescheduleTime(e.target.value)} className="rounded-lg border border-[#dce6f7] bg-[#f8fbff] px-2.5 py-1.5 text-[#0b1b3b]" />
          <input type="text" aria-label="Reschedule reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (optional)" className="rounded-lg border border-[#dce6f7] bg-[#f8fbff] px-2.5 py-1.5 text-[#0b1b3b] placeholder:text-[#6b7fa3]" />
          <div className="flex gap-2 sm:col-span-3">
            <button type="submit" disabled={busy} className="rounded-lg bg-[#2563eb] px-3 py-1.5 font-semibold text-white hover:bg-[#1d4ed8] disabled:opacity-50">
              Save New Time
            </button>
            <button type="button" onClick={() => setRescheduleOpen(false)} className="rounded-lg border border-[#dce6f7] px-3 py-1.5 text-[#243656]">
              Close
            </button>
          </div>
        </form>
      ) : null}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {canConfirm ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void onAction(booking.booking_id, "confirm", { revision: booking.revision })}
            className="inline-flex items-center gap-1 rounded-xl bg-[#2563eb] px-3 py-1.5 font-bold text-white hover:bg-[#1d4ed8] hover:opacity-90 disabled:opacity-50"
          >
            {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
            Confirm
          </button>
        ) : null}
        {!isTerminal ? (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={() => setRescheduleOpen((v) => !v)}
              className="inline-flex items-center gap-1 rounded-xl border border-[#dce6f7] px-3 py-1.5 font-medium text-[#1e2f4d] hover:bg-[#eff5ff] disabled:opacity-50"
            >
              <CalendarClock className="size-3.5" /> Reschedule
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void onAction(booking.booking_id, "cancel", { revision: booking.revision })}
              className="inline-flex items-center gap-1 rounded-xl border border-red-200 px-3 py-1.5 font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
            >
              <XCircle className="size-3.5" /> Cancel
            </button>
          </>
        ) : null}
        <button
          type="button"
          onClick={() => void toggleAudit()}
          aria-expanded={auditOpen}
          className="ml-auto inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-[#566a8f] hover:text-[#0b1b3b]"
        >
          <History className="size-3.5" />
          Audit Log
          {auditOpen ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
        </button>
      </div>

      {auditOpen ? (
        <div className="mt-2.5 rounded-xl border border-[#dce6f7] bg-[#f8fbff] p-3">
          {loadingAudit ? (
            <p className="text-[#566a8f]">Loading audit trail…</p>
          ) : auditItems.length === 0 ? (
            <p className="text-[#566a8f]">No audit entries recorded yet.</p>
          ) : (
            <ul className="space-y-1.5">
              {auditItems.map((entry, idx) => (
                <li key={entry.audit_id ?? idx} className="text-[11px] text-[#243656]">
                  <span className="font-semibold">{entry.action}</span>
                  {entry.from_status && entry.to_status ? ` (${entry.from_status} → ${entry.to_status})` : ""}
                  {entry.reason ? ` — ${entry.reason}` : ""}
                  {entry.created_at ? <span className="ml-2 text-[#566a8f]">{entry.created_at.slice(0, 16)}</span> : null}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
    </article>
  )
}
