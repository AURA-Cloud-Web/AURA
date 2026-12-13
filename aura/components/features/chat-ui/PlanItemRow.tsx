"use client"

import { Clock, ExternalLink, MapPin, Shield, Users, Video } from "lucide-react"
import { cn } from "@/lib/utils"
import type { AvailabilitySummary, CalendarActionData } from "@/lib/chat-types"
import { conflictBadgeClass, formatCalendarDest, formatPlanDuration } from "./calendar-plan-presentation"

export function PlanBookingMeta({
  facultyName,
  location,
  meetingLink,
  availabilitySummary,
}: {
  facultyName?: string | null
  location?: string | null
  meetingLink?: string | null
  availabilitySummary?: AvailabilitySummary | null
}) {
  if (!facultyName && !location && !meetingLink && !availabilitySummary) return null
  return (
    <div className="mt-2 space-y-2">
      {(facultyName || location || meetingLink) ? (
        <div className="flex flex-wrap items-center gap-3 text-xs text-neutral-300">
          {facultyName ? <span>Faculty: {facultyName}</span> : null}
          {location ? (
            <span className="inline-flex items-center gap-1 text-neutral-400">
              <MapPin className="size-3" /> {location}
            </span>
          ) : null}
          {meetingLink ? (
            <a href={meetingLink} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-theme-yellow hover:underline">
              <Video className="size-3" /> Meeting link
            </a>
          ) : null}
        </div>
      ) : null}
      {availabilitySummary ? (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-aura-sky/25 bg-theme-black/35 px-3 py-2 text-xs text-neutral-200">
          <Users className="size-3.5 shrink-0 text-aura-sky" />
          <span>
            {availabilitySummary.status_label ??
              `${availabilitySummary.available_count ?? 0}/${availabilitySummary.total_participants ?? 0} participants available`}
          </span>
          {availabilitySummary.completeness && availabilitySummary.completeness !== "complete" ? (
            <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] text-amber-200">
              {availabilitySummary.completeness.replace(/_/g, " ")}
            </span>
          ) : null}
          {availabilitySummary.privacy_note ? (
            <span className="inline-flex items-center gap-1 text-[11px] text-neutral-400">
              <Shield className="size-3" /> {availabilitySummary.privacy_note}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

export function PlanItemRow({ item }: { item: NonNullable<CalendarActionData["plan_items"]>[number] }) {
  return (
    <li className="rounded-lg border border-theme-gray-light bg-theme-black/40 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="rounded bg-theme-gray-light px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-neutral-300">
              {item.action_type.replace(/_/g, " ")}
            </span>
            <p className="text-sm font-semibold text-neutral-100">{item.title}</p>
          </div>
          <p className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-neutral-400">
            <Clock className="size-3 shrink-0" />
            <span>{item.date} · {item.start_time} – {item.end_time} ({formatPlanDuration(item.duration_minutes)})</span>
            <span>· {formatCalendarDest(item.calendar_id)}</span>
          </p>
          {item.location ? (
            <p className="mt-1 flex items-center gap-1 text-xs text-neutral-400">
              <MapPin className="size-3 shrink-0" />
              <span>{item.location}</span>
            </p>
          ) : null}
          {item.attendees && item.attendees.length > 0 ? (
            <p className="mt-1 flex items-center gap-1 text-xs text-neutral-400">
              <Users className="size-3 shrink-0" />
              <span>{item.attendees.join(", ")}</span>
            </p>
          ) : null}
          {item.reason ? <p className="mt-1 text-xs text-neutral-400">{item.reason}</p> : null}
          {item.error ? <p className="mt-1 text-xs text-theme-red">{item.error}</p> : null}
        </div>
        <div className="flex flex-col items-end gap-1">
          <span className={cn("rounded-full border px-2 py-0.5 text-[10px] font-medium", conflictBadgeClass(item.conflict_status))}>
            {item.conflict_status.replace(/_/g, " ")}
          </span>
          {item.status ? (
            <span className="text-[10px] font-medium uppercase text-neutral-400">
              {item.status}{item.verified === true ? " · Verified" : item.verified === false ? " · Unverified" : ""}
            </span>
          ) : null}
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        {item.meeting_link ? (
          <a
            href={item.meeting_link}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-xs text-theme-yellow hover:underline"
          >
            <Video className="size-3" /> Meeting link
          </a>
        ) : null}
        {item.html_link ? (
          <a
            href={item.html_link}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-xs text-theme-yellow hover:underline"
          >
            View in Google Calendar <ExternalLink className="size-3" />
          </a>
        ) : null}
      </div>
    </li>
  )
}
