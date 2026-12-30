"use client"

import { useState } from "react"
import Link from "next/link"
import { AlertTriangle, CalendarDays, Headset, Loader2, MapPin, Plus, Users, Video, XCircle } from "lucide-react"
import { FieldError } from "@/components/ui/field-error"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { LoadMore } from "@/components/ui/load-more"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { useSharedEvents } from "@/hooks/use-shared-events"
import type { SharedEventRSVPStatus, SharedEventVisibility } from "@/lib/chat-types"

const VISIBILITY_FILTERS = ["ALL", "university", "department", "cohort", "invite_only"] as const

export function SharedEventsPanel({
  enabled = true,
  allowCreateOverride,
}: {
  enabled?: boolean
  allowCreateOverride?: boolean
}) {
  const {
    events,
    canCreate,
    loading,
    hasLoadedOnce,
    refreshing,
    submitting,
    busyEventId,
    error,
    refetch,
    hasMore,
    loadingMore,
    loadMore,
    createEvent,
    rsvpEvent,
    cancelEvent,
  } = useSharedEvents({ enabled })
  const [visibilityFilter, setVisibilityFilter] = useState<(typeof VISIBILITY_FILTERS)[number]>("ALL")
  const [showCreate, setShowCreate] = useState(false)
  const [title, setTitle] = useState("")
  const [category, setCategory] = useState("seminar")
  const [visibility, setVisibility] = useState<SharedEventVisibility>("department")
  const [date, setDate] = useState("")
  const [startTime, setStartTime] = useState("15:00")
  const [endTime, setEndTime] = useState("16:00")
  const [location, setLocation] = useState("")
  const [description, setDescription] = useState("")
  const { show, clear, clearEdited, field, error: fieldError } = useFieldErrors<"title" | "date" | "start" | "end">()

  const canCreateEvent = allowCreateOverride ?? canCreate
  const filtered =
    visibilityFilter === "ALL" ? events : events.filter((e) => e.visibility === visibilityFilter)

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!show({
      title: title.trim().length < 2 ? "Give the event a title." : undefined,
      date: !date ? "Pick a date." : undefined,
      start: !startTime ? "Pick a start time." : undefined,
      end: !endTime ? "Pick an end time." : startTime && startTime >= endTime ? "End time must be after start time." : undefined,
    })) return
    const ok = await createEvent({
      title: title.trim(),
      description: description.trim() || undefined,
      category,
      visibility,
      start_at: `${date}T${startTime}:00`,
      end_at: `${date}T${endTime}:00`,
      location: location.trim() || undefined,
    })
    if (ok) {
      setTitle("")
      setDescription("")
      setLocation("")
      setShowCreate(false)
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card p-4">
        <div>
          <h2 className="text-sm font-bold text-foreground">Shared Campus &amp; Department Events</h2>
          <p className="mt-0.5 text-xs text-aura-slate">
            Seminars, club sessions, workshops, and academic events visible to your university scope.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {refreshing ? (
            <span className="inline-flex items-center gap-1 text-[10px] text-aura-slate">
              <Loader2 className="size-3 animate-spin" /> Updating…
            </span>
          ) : null}
          <Link
            href="/book?topic=events"
            className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-3.5 py-2 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
          >
            <Headset className="size-3.5" />
            Reply by Chat
          </Link>
          {canCreateEvent ? (
            <button
              type="button"
              onClick={() => setShowCreate((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-3.5 py-2 text-xs font-bold text-primary-foreground hover:bg-action-hover hover:opacity-90"
            >
              <Plus className="size-3.5" /> Create Event
            </button>
          ) : null}
        </div>
      </div>

      {error ? (
        <div role="alert" className="flex items-start justify-between gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2 hover:text-foreground">
            Retry
          </button>
        </div>
      ) : null}

      {showCreate && canCreateEvent ? (
        <form noValidate onChange={clearEdited} onSubmit={(e) => void handleCreate(e)} className="rounded-2xl border border-blue-200 bg-card/85 p-5 space-y-3 text-xs">
          <h3 className="text-sm font-bold text-foreground">Publish Shared Event</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <input {...field("title")} type="text" aria-label="Event title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Event title (e.g. AI Seminar)" className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-foreground placeholder:text-quiet" />
              <FieldError {...fieldError("title")} />
            </div>
            <select aria-label="Event category" value={category} onChange={(e) => setCategory(e.target.value)} className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-foreground">
              <option value="seminar">Department Seminar</option>
              <option value="workshop">Workshop</option>
              <option value="club_meeting">Club Session</option>
              <option value="academic">Academic Event</option>
              <option value="committee">Committee Meeting</option>
            </select>
            <select aria-label="Event visibility" value={visibility} onChange={(e) => setVisibility(e.target.value as SharedEventVisibility)} className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-foreground">
              <option value="department">Department</option>
              <option value="university">University-wide</option>
              <option value="cohort">Cohort</option>
              <option value="invite_only">Invite only</option>
            </select>
            <div>
              <input {...field("date")} type="date" aria-label="Event date" value={date} onChange={(e) => setDate(e.target.value)} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-foreground" />
              <FieldError {...fieldError("date")} />
            </div>
            <div>
              <div className="flex items-center gap-2">
              <input {...field("start")} type="time" aria-label="Start time" value={startTime} onChange={(e) => { setStartTime(e.target.value); clear("end") }} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-2.5 py-2 text-foreground" />
              <span className="text-aura-slate">–</span>
              <input {...field("end")} type="time" aria-label="End time" value={endTime} onChange={(e) => setEndTime(e.target.value)} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-2.5 py-2 text-foreground" />
              </div>
              <FieldError {...fieldError("start")} />
              <FieldError {...fieldError("end")} />
            </div>
            <input type="text" aria-label="Event location" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Venue / Room" className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-foreground placeholder:text-quiet sm:col-span-2" />
            <input type="text" aria-label="Event description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Summary (optional)" className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-foreground placeholder:text-quiet sm:col-span-2" />
          </div>
          <div className="flex gap-2">
            <button type="submit" disabled={submitting} className="rounded-xl bg-primary px-4 py-2 font-bold text-primary-foreground hover:bg-action-hover disabled:opacity-50">
              {submitting ? "Publishing…" : "Publish Event"}
            </button>
            <button type="button" onClick={() => setShowCreate(false)} className="rounded-xl border border-border px-4 py-2 text-aura-navy-soft">
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      <div className="flex flex-wrap gap-1.5">
        {VISIBILITY_FILTERS.map((vis) => (
          <button
            key={vis}
            type="button"
            onClick={() => setVisibilityFilter(vis)}
            className={cn(
              "rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase transition-colors",
              visibilityFilter === vis
                ? "border-blue-300 bg-accent text-aura-cobalt"
                : "border-border bg-aura-surface-subtle text-aura-slate hover:text-foreground",
            )}
          >
            {vis.replace(/_/g, " ")}
          </button>
        ))}
      </div>

      {loading && !hasLoadedOnce ? (
        <CardsSkeleton label="Loading campus events…" />
      ) : filtered.length === 0 ? (
        <div className="rounded-2xl border border-border bg-card p-6 text-center text-xs text-aura-slate">
          No shared campus events scheduled for this visibility scope yet.
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((ev) => {
            const busy = busyEventId === ev.event_id
            const isCancelled = ev.status?.toUpperCase() === "CANCELLED"
            return (
              <article key={ev.event_id} className="rounded-2xl border border-border bg-card/75 p-4 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold text-foreground">{ev.title}</h3>
                      <span className="rounded-full border border-blue-200 bg-accent px-2 py-0.5 text-[10px] font-semibold uppercase text-aura-cobalt">
                        {ev.visibility.replace(/_/g, " ")}
                      </span>
                      <span className="rounded-full border border-border bg-aura-surface-subtle px-2 py-0.5 text-[10px] uppercase text-aura-slate">
                        {ev.category}
                      </span>
                      {isCancelled ? (
                        <span className="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] font-semibold uppercase text-destructive">
                          Cancelled
                        </span>
                      ) : null}
                    </div>
                    {ev.description ? <p className="mt-1 text-aura-slate">{ev.description}</p> : null}
                  </div>
                  {typeof ev.participant_count === "number" ? (
                    <span className="inline-flex items-center gap-1 text-aura-slate">
                      <Users className="size-3.5" /> {ev.participant_count}{ev.max_participants ? `/${ev.max_participants}` : ""}
                    </span>
                  ) : null}
                </div>

                <div className="mt-2.5 flex flex-wrap items-center gap-3 text-aura-navy-soft">
                  <span className="inline-flex items-center gap-1">
                    <CalendarDays className="size-3.5 text-aura-cobalt" />
                    {ev.date ?? ev.start_at.slice(0, 10)} · {ev.start_time ?? ev.start_at.slice(11, 16)}–{ev.end_time ?? ev.end_at.slice(11, 16)}
                  </span>
                  {ev.location ? <span className="inline-flex items-center gap-1 text-aura-slate"><MapPin className="size-3.5" /> {ev.location}</span> : null}
                  {ev.meeting_link ? <a href={ev.meeting_link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-aura-cobalt hover:underline"><Video className="size-3.5" /> Link</a> : null}
                </div>

                {ev.has_conflict ? (
                  <p className="mt-2 flex items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-amber-800">
                    <AlertTriangle className="size-3.5 shrink-0" />
                    <span>{ev.conflict_summary ?? "Overlaps with an item on your timetable or calendar."}</span>
                  </p>
                ) : null}

                {!isCancelled ? (
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    {(["going", "interested", "declined"] as SharedEventRSVPStatus[]).map((rsvp) => (
                      <button
                        key={rsvp}
                        type="button"
                        disabled={busy}
                        aria-pressed={ev.my_rsvp === rsvp}
                        onClick={() => void rsvpEvent(ev.event_id, rsvp)}
                        className={cn(
                          "rounded-xl border px-3 py-1.5 text-xs font-medium capitalize transition-colors disabled:opacity-50",
                          ev.my_rsvp === rsvp
                            ? "border-aura-cobalt bg-accent font-semibold text-aura-cobalt"
                            : "border-border bg-aura-surface-subtle text-aura-navy-soft hover:text-foreground",
                        )}
                      >
                        {rsvp}
                      </button>
                    ))}
                    {ev.can_edit ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void cancelEvent(ev.event_id)}
                        className="ml-auto inline-flex items-center gap-1 rounded-xl border border-red-200 px-3 py-1.5 text-xs font-medium text-destructive hover:bg-red-50 disabled:opacity-50"
                      >
                        <XCircle className="size-3.5" /> Cancel Event
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </article>
            )
          })}
        </div>
      )}
      {hasMore ? <LoadMore loading={loadingMore} onClick={() => void loadMore()} /> : null}
    </div>
  )
}
