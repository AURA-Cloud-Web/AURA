"use client"

import { useState } from "react"
import Link from "next/link"
import { AlertTriangle, CalendarDays, Check, Headset, MapPin, Plus, Users, Video } from "lucide-react"
import { DateTile, EmptyState, ErrorNotice, FilterChips, PageHeading, StatusPill } from "@/components/ui/aura-primitives"
import { Button, buttonVariants } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { inputClass } from "@/components/ui/fields"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { humanize, whenOf } from "@/lib/labels"
import { LoadMore } from "@/components/ui/load-more"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { useSharedEvents } from "@/hooks/use-shared-events"
import type { SharedEventRSVPStatus, SharedEventVisibility } from "@/lib/chat-types"

const VISIBILITY_NAMES: Record<string, string> = {
  university: "Whole university",
  department: "Department",
  cohort: "Cohort",
  invite_only: "Invite only",
}

const REPLIES: { value: SharedEventRSVPStatus; label: string }[] = [
  { value: "going", label: "Going" },
  { value: "interested", label: "Interested" },
  { value: "declined", label: "Can't go" },
]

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
  const [visibilityFilter, setVisibilityFilter] = useState("ALL")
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
  const scopes = [...new Set(events.map((e) => e.visibility as string))]
  const shownScope = scopes.includes(visibilityFilter) ? visibilityFilter : "ALL"
  const filtered = shownScope === "ALL" ? events : events.filter((e) => e.visibility === shownScope)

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
    <div className="space-y-6">
      <PageHeading title="Campus events" description="Seminars, workshops and club sessions you can join." refreshing={refreshing}>
        <Link href="/book?topic=events" className={buttonVariants({ variant: "outline" })}>
          <Headset aria-hidden="true" /> Reply by chat
        </Link>
        {canCreateEvent ? (
          <Button onClick={() => setShowCreate((v) => !v)}>
            <Plus aria-hidden="true" /> Create event
          </Button>
        ) : null}
      </PageHeading>

      {error ? <ErrorNotice onRetry={() => void refetch()}>{error}</ErrorNotice> : null}

      {showCreate && canCreateEvent ? (
        <form noValidate onChange={clearEdited} onSubmit={(e) => void handleCreate(e)} className="space-y-4 rounded-2xl border border-border bg-card p-4 text-sm sm:p-5">
          <h3 className="text-base font-semibold tracking-tight text-foreground">New event</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <input {...field("title")} type="text" aria-label="Event title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Event title (e.g. AI Seminar)" className={inputClass} />
              <FieldError {...fieldError("title")} />
            </div>
            <select aria-label="Event category" value={category} onChange={(e) => setCategory(e.target.value)} className={inputClass}>
              <option value="seminar">Department seminar</option>
              <option value="workshop">Workshop</option>
              <option value="club_meeting">Club session</option>
              <option value="academic">Academic event</option>
              <option value="committee">Committee meeting</option>
            </select>
            <select aria-label="Event visibility" value={visibility} onChange={(e) => setVisibility(e.target.value as SharedEventVisibility)} className={inputClass}>
              <option value="department">Department</option>
              <option value="university">Whole university</option>
              <option value="cohort">Cohort</option>
              <option value="invite_only">Invite only</option>
            </select>
            <div>
              <input {...field("date")} type="date" aria-label="Event date" value={date} onChange={(e) => setDate(e.target.value)} className={inputClass} />
              <FieldError {...fieldError("date")} />
            </div>
            <div>
              <div className="flex items-center gap-2">
              <input {...field("start")} type="time" aria-label="Start time" value={startTime} onChange={(e) => { setStartTime(e.target.value); clear("end") }} className={inputClass} />
              <span className="text-aura-slate">to</span>
              <input {...field("end")} type="time" aria-label="End time" value={endTime} onChange={(e) => setEndTime(e.target.value)} className={inputClass} />
              </div>
              <FieldError {...fieldError("start")} />
              <FieldError {...fieldError("end")} />
            </div>
            <input type="text" aria-label="Event location" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Venue / Room" className={`${inputClass} sm:col-span-2`} />
            <input type="text" aria-label="Event description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Summary (optional)" className={`${inputClass} sm:col-span-2`} />
          </div>
          <div className="flex gap-2">
            <Button type="submit" disabled={submitting}>{submitting ? "Publishing…" : "Publish event"}</Button>
            <Button variant="ghost" onClick={() => setShowCreate(false)}>Cancel</Button>
          </div>
        </form>
      ) : null}

      <FilterChips
        label="Show"
        value={shownScope}
        onChange={setVisibilityFilter}
        options={[{ value: "ALL", label: "All" }, ...scopes.map((value) => ({ value, label: VISIBILITY_NAMES[value] ?? humanize(value) }))]}
      />

      {loading && !hasLoadedOnce ? (
        <CardsSkeleton label="Loading campus events…" />
      ) : filtered.length === 0 ? (
        <EmptyState icon={CalendarDays} title="No events yet">
          New seminars, workshops and club sessions appear here when someone publishes them.
        </EmptyState>
      ) : (
        <div className="divide-y divide-border rounded-2xl border border-border bg-card">
          {filtered.map((ev) => {
            const busy = busyEventId === ev.event_id
            const isCancelled = ev.status?.toUpperCase() === "CANCELLED"
            const when = whenOf(ev)
            return (
              <article key={ev.event_id} className="flex gap-4 p-4 text-sm sm:p-5">
                <DateTile day={when.day} muted={isCancelled} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1.5">
                    <h3 className="min-w-0 text-pretty text-base font-semibold leading-snug tracking-tight text-foreground">{ev.title}</h3>
                    {isCancelled ? (
                      <StatusPill tone="error">Cancelled</StatusPill>
                    ) : (
                      <StatusPill>{humanize(ev.category)}</StatusPill>
                    )}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-aura-slate">
                    <span className="font-medium tabular-nums text-foreground">{when.start} to {when.end}</span>
                    {ev.location ? <span className="inline-flex items-center gap-1.5"><MapPin className="size-3.5" aria-hidden="true" /> {ev.location}</span> : null}
                    <span>{VISIBILITY_NAMES[ev.visibility] ?? humanize(ev.visibility)}</span>
                    {typeof ev.participant_count === "number" ? (
                      <span className="inline-flex items-center gap-1.5">
                        <Users className="size-3.5" aria-hidden="true" /> {ev.participant_count}{ev.max_participants ? ` of ${ev.max_participants} places` : ev.participant_count === 1 ? " person" : " people"}
                      </span>
                    ) : null}
                    {ev.meeting_link ? <a href={ev.meeting_link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 font-medium text-aura-cobalt hover:underline"><Video className="size-3.5" aria-hidden="true" /> Join online</a> : null}
                  </div>
                  {ev.description ? <p className="mt-2 max-w-prose text-pretty text-aura-slate">{ev.description}</p> : null}

                  {ev.has_conflict ? (
                    <p className="mt-3 flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-amber-800">
                      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                      <span>{ev.conflict_summary ?? "Overlaps with an item on your timetable or calendar."}</span>
                    </p>
                  ) : null}

                  {!isCancelled ? (
                    <div className="mt-3 flex flex-wrap items-center gap-1.5">
                      {REPLIES.map(({ value, label }) => {
                        const chosen = ev.my_rsvp === value
                        return (
                          <Button
                            key={value}
                            size="sm"
                            variant="outline"
                            disabled={busy}
                            aria-pressed={chosen}
                            onClick={() => void rsvpEvent(ev.event_id, value)}
                            className={chosen ? "border-hover-line bg-accent text-accent-foreground" : undefined}
                          >
                            {chosen ? <Check aria-hidden="true" /> : null} {label}
                          </Button>
                        )
                      })}
                      {ev.can_edit ? (
                        <Button variant="destructive" size="sm" disabled={busy} onClick={() => void cancelEvent(ev.event_id)} className="sm:ml-auto">
                          Cancel event
                        </Button>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              </article>
            )
          })}
        </div>
      )}
      {hasMore ? <LoadMore loading={loadingMore} onClick={() => void loadMore()} /> : null}
    </div>
  )
}
