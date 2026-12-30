"use client"

import { ExternalLink, MapPin, Users, Video } from "lucide-react"
import { StatusPill } from "@/components/ui/aura-primitives"
import { humanize, shortDay } from "@/lib/labels"
import type { AvailabilitySummary, CalendarActionData } from "@/lib/chat-types"
import { conflictStatus, formatCalendarDest, formatPlanDuration } from "./calendar-plan-presentation"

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
        <div className="flex flex-wrap items-center gap-3 text-xs text-aura-navy-soft">
          {facultyName ? <span className="font-medium">With {facultyName}</span> : null}
          {location ? (
            <span className="inline-flex items-center gap-1 text-aura-slate">
              <MapPin className="size-3" /> {location}
            </span>
          ) : null}
          {meetingLink ? (
            <a href={meetingLink} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-aura-cobalt hover:underline">
              <Video className="size-3" /> Meeting link
            </a>
          ) : null}
        </div>
      ) : null}
      {availabilitySummary ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl bg-muted px-3.5 py-2.5 text-sm text-aura-navy-soft">
          <span className="font-medium">
            {availabilitySummary.status_label ??
              `${availabilitySummary.available_count ?? 0} of ${availabilitySummary.total_participants ?? 0} people free`}
          </span>
          {availabilitySummary.completeness && availabilitySummary.completeness !== "complete" ? (
            <StatusPill tone="warning">{humanize(availabilitySummary.completeness)}</StatusPill>
          ) : null}
          {availabilitySummary.privacy_note ? (
            <span className="text-xs text-quiet">{availabilitySummary.privacy_note}</span>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

export function PlanItemRow({ item }: { item: NonNullable<CalendarActionData["plan_items"]>[number] }) {
  const conflict = conflictStatus(item.conflict_status)
  return (
    <li className="py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-foreground">{item.title}</p>
          <p className="mt-0.5 text-sm tabular-nums text-aura-slate">
            {item.date ? `${shortDay(item.date)}, ` : ""}{item.start_time} – {item.end_time} ({formatPlanDuration(item.duration_minutes)})
          </p>
          <p className="text-xs text-quiet">{humanize(item.action_type)} in {formatCalendarDest(item.calendar_id)}</p>
          {item.location ? (
            <p className="mt-1 flex items-center gap-1 text-xs text-aura-slate">
              <MapPin className="size-3 shrink-0" />
              <span>{item.location}</span>
            </p>
          ) : null}
          {item.attendees && item.attendees.length > 0 ? (
            <p className="mt-1 flex items-center gap-1 text-xs text-aura-slate">
              <Users className="size-3 shrink-0" />
              <span>{item.attendees.join(", ")}</span>
            </p>
          ) : null}
          {item.reason ? <p className="mt-1 text-xs text-aura-slate">{item.reason}</p> : null}
          {item.error ? <p className="mt-1 text-xs font-medium text-destructive">{item.error}</p> : null}
        </div>
        <div className="flex flex-col items-end gap-1">
          <StatusPill tone={conflict.tone}>{conflict.label}</StatusPill>
          {item.status ? (
            <span className="text-xs text-quiet">
              {humanize(item.status)}{item.verified === true ? ", checked" : item.verified === false ? ", not checked" : ""}
            </span>
          ) : null}
        </div>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-3 empty:hidden">
        {item.meeting_link ? (
          <a
            href={item.meeting_link}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-xs font-medium text-aura-cobalt hover:underline"
          >
            <Video className="size-3" /> Meeting link
          </a>
        ) : null}
        {item.html_link ? (
          <a
            href={item.html_link}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-xs font-medium text-aura-cobalt hover:underline"
          >
            View in Google Calendar <ExternalLink className="size-3" />
          </a>
        ) : null}
      </div>
    </li>
  )
}
