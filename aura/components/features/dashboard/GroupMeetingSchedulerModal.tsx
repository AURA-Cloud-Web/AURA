"use client"

import { useState } from "react"
import { Loader2, Search, X } from "lucide-react"
import { ErrorNotice, StatusPill, SurfaceCard, type StatusTone } from "@/components/ui/aura-primitives"
import { inputClass, labelClass } from "@/components/ui/fields"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { humanize, shortDay } from "@/lib/labels"
import { cn } from "@/lib/utils"
import type {
  AppointmentRecord,
  DirectoryParticipant,
  GroupSlotCandidate,
} from "@/lib/chat-types"
import type { CreateBookingInput, FindCommonSlotsInput } from "@/hooks/use-calendar-bookings"

interface GroupMeetingSchedulerModalProps {
  submitting: boolean
  onSearchDirectory: (query: string, role?: "faculty" | "student" | "all") => Promise<DirectoryParticipant[]>
  onFindCommonSlots: (
    input: FindCommonSlotsInput,
  ) => Promise<{ candidates: GroupSlotCandidate[]; completeness?: string; warnings?: string[] }>
  onCreateGroupMeeting: (input: CreateBookingInput) => Promise<AppointmentRecord | null>
  onClose: () => void
}

function tomorrowIso(): string {
  return new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString().slice(0, 10)
}

const AVAILABILITY_TONE: Record<string, StatusTone> = { free: "success", tentative: "warning", busy: "error" }

export function GroupMeetingSchedulerModal({
  submitting,
  onSearchDirectory,
  onFindCommonSlots,
  onCreateGroupMeeting,
  onClose,
}: GroupMeetingSchedulerModalProps) {
  const [query, setQuery] = useState("")
  const [searching, setSearching] = useState(false)
  const [directory, setDirectory] = useState<DirectoryParticipant[]>([])
  const [selected, setSelected] = useState<Array<{ person: DirectoryParticipant; required: boolean }>>([])
  const [date, setDate] = useState(tomorrowIso)
  const [duration, setDuration] = useState(45)
  const [period, setPeriod] = useState<"any" | "morning" | "afternoon" | "evening">("any")
  const [finding, setFinding] = useState(false)
  const [candidates, setCandidates] = useState<GroupSlotCandidate[]>([])
  const [warnings, setWarnings] = useState<string[]>([])
  const [chosenSlot, setChosenSlot] = useState<GroupSlotCandidate | null>(null)
  const [title, setTitle] = useState("")
  const [location, setLocation] = useState("")
  const [formError, setFormError] = useState<string | null>(null)
  const { show, clear, clearEdited, field, choice, error: fieldError } = useFieldErrors<"people" | "date" | "slot" | "title">()

  const handleSearch = async () => {
    setSearching(true)
    setFormError(null)
    try {
      setDirectory(await onSearchDirectory(query, "all"))
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not search the directory. Try again.")
    } finally {
      setSearching(false)
    }
  }

  const addParticipant = (person: DirectoryParticipant, required: boolean) => {
    setSelected((prev) => {
      if (prev.some((p) => p.person.erp_id === person.erp_id)) return prev
      return [...prev, { person, required }]
    })
    clear("people")
  }

  const handleFindSlots = async () => {
    if (!show({
      people: selected.length === 0 ? "Add at least one person." : undefined,
      date: !date ? "Pick a date." : undefined,
    })) return
    setFinding(true)
    setFormError(null)
    setChosenSlot(null)
    try {
      const requiredIds = selected.filter((s) => s.required).map((s) => s.person.erp_id)
      const optionalIds = selected.filter((s) => !s.required).map((s) => s.person.erp_id)
      const res = await onFindCommonSlots({
        participant_erp_ids: requiredIds.length > 0 ? requiredIds : optionalIds,
        optional_erp_ids: requiredIds.length > 0 ? optionalIds : [],
        date,
        duration_minutes: duration,
        preferred_period: period,
        limit: 5,
      })
      setCandidates(res.candidates)
      setWarnings(res.warnings ?? [])
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not look for a common time. Try again.")
    } finally {
      setFinding(false)
    }
  }

  const handleSchedule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!show({
      people: selected.length === 0 ? "Add at least one person." : undefined,
      slot: selected.length > 0 && !chosenSlot ? "Choose a time first." : undefined,
      title: title.trim().length < 2 ? "Give the meeting a name." : undefined,
    }) || !chosenSlot) return
    const created = await onCreateGroupMeeting({
      booking_type: "group_meeting",
      title: title.trim(),
      participant_erp_ids: selected.filter((s) => s.required).map((s) => s.person.erp_id),
      optional_erp_ids: selected.filter((s) => !s.required).map((s) => s.person.erp_id),
      start_at: chosenSlot.start_at,
      end_at: chosenSlot.end_at,
      duration_minutes: chosenSlot.duration_minutes,
      location: location.trim() || undefined,
    })
    if (created) onClose()
  }

  return (
    <SurfaceCard padding="lg">
    <form noValidate onChange={clearEdited} onSubmit={(e) => void handleSchedule(e)} className="space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold tracking-tight text-foreground">Set up a group meeting</h3>
          <p className="mt-0.5 text-pretty text-sm text-aura-slate">
            AURA looks for a time everyone is free. It only sees free or busy, never what is on a calendar.
          </p>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close" className="-mr-2 -mt-1">
          <X aria-hidden="true" />
        </Button>
      </div>

      {formError ? <ErrorNotice>{formError}</ErrorNotice> : null}

      <div>
        <div className="flex gap-2">
          <input
            {...field("people")}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              // Enter searches here. It must not send the whole form.
              if (e.key !== "Enter") return
              e.preventDefault()
              void handleSearch()
            }}
            placeholder="Name or email"
            aria-label="Search participants"
            className={`${inputClass} min-w-0 flex-1`}
          />
          <Button variant="outline" disabled={searching} onClick={() => void handleSearch()}>
            {searching ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Search aria-hidden="true" />}
            Search
          </Button>
        </div>
        <FieldError {...fieldError("people")} />

        {directory.length > 0 ? (
          <ul className="mt-3 divide-y divide-border rounded-xl border border-border">
            {directory.map((person) => (
              <li key={person.erp_id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2 pl-3.5 pr-2">
                <span className="min-w-0 text-sm">
                  <span className="font-medium text-foreground">{person.full_name}</span>{" "}
                  <span className="text-xs text-quiet">{humanize(person.role)}</span>
                </span>
                {selected.some((s) => s.person.erp_id === person.erp_id) ? (
                  <span className="px-3 text-xs text-quiet">Added</span>
                ) : (
                  <span className="flex gap-1">
                    <Button variant="outline" size="sm" aria-label={`Add ${person.full_name}, must attend`} onClick={() => addParticipant(person, true)}>
                      Must attend
                    </Button>
                    <Button variant="ghost" size="sm" aria-label={`Add ${person.full_name}, optional`} onClick={() => addParticipant(person, false)}>
                      Optional
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        ) : null}

        {selected.length > 0 ? (
          <ul aria-label="Invited" className="mt-3 flex flex-wrap gap-2">
            {selected.map(({ person, required }) => (
              <li key={person.erp_id} className="inline-flex items-center gap-1.5 rounded-full border border-hover-line bg-accent py-0.5 pl-3.5 pr-1 text-sm text-foreground">
                {person.full_name}
                {required ? null : <span className="text-xs text-aura-slate">optional</span>}
                <Button
                  variant="ghost"
                  size="icon"
                  className="size-7 rounded-full pointer-coarse:size-10"
                  aria-label={`Remove ${person.full_name}`}
                  onClick={() => setSelected((prev) => prev.filter((p) => p.person.erp_id !== person.erp_id))}
                >
                  <X aria-hidden="true" />
                </Button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-[1fr_1fr_1fr_auto]">
        <div className="max-sm:col-span-2">
          <label>
            <span className={labelClass}>Date</span>
            <input {...field("date")} type="date" value={date} onChange={(e) => setDate(e.target.value)} className={inputClass} />
          </label>
          <FieldError {...fieldError("date")} />
        </div>
        <label>
          <span className={labelClass}>How long</span>
          <select value={duration} onChange={(e) => setDuration(Number(e.target.value))} className={inputClass}>
            {[30, 45, 60, 90].map((minutes) => <option key={minutes} value={minutes}>{minutes} minutes</option>)}
          </select>
        </label>
        <label>
          <span className={labelClass}>Time of day</span>
          <select value={period} onChange={(e) => setPeriod(e.target.value as typeof period)} className={inputClass}>
            <option value="any">Any time</option>
            <option value="morning">Morning</option>
            <option value="afternoon">Afternoon</option>
            <option value="evening">Evening</option>
          </select>
        </label>
        <Button variant="outline" className="self-end max-sm:col-span-2" {...choice("slot")} disabled={finding} onClick={() => void handleFindSlots()}>
          {finding ? "Looking…" : "Find a time"}
        </Button>
      </div>
      <FieldError {...fieldError("slot")} />

      {warnings.map((warning, index) => (
        <p key={index} className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">{warning}</p>
      ))}

      {candidates.length > 0 ? (
        <div role="group" aria-label="Times that work" className="space-y-2">
          {candidates.map((cand) => {
            const active = chosenSlot?.start_at === cand.start_at
            return (
              <button
                key={cand.start_at}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  setChosenSlot(cand)
                  clear("slot")
                }}
                className={cn(
                  "flex w-full flex-col gap-2 rounded-xl border p-3.5 text-left transition-colors",
                  active ? "border-primary bg-accent" : "border-input hover:border-hover-line hover:bg-accent",
                )}
              >
                <span className="flex w-full flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                  <span className="text-sm font-semibold tabular-nums text-foreground">
                    {shortDay(cand.date)}, {cand.start_time}–{cand.end_time}
                  </span>
                  <span className="text-xs text-aura-slate">{cand.available_count} of {cand.total_count} free</span>
                </span>
                {cand.rank_reasons.length > 0 ? (
                  <span className="text-xs text-aura-slate">{cand.rank_reasons.join(", ")}</span>
                ) : null}
                {cand.participant_availability && cand.participant_availability.length > 0 ? (
                  <span className="flex flex-wrap gap-1.5">
                    {cand.participant_availability.map((pa) => {
                      const state = pa.availability_state ?? pa.state ?? "unknown"
                      return (
                        <StatusPill key={pa.erp_id} tone={AVAILABILITY_TONE[state] ?? "neutral"}>
                          {pa.name ?? pa.display_name ?? pa.erp_id}: {state}
                        </StatusPill>
                      )
                    })}
                  </span>
                ) : null}
              </button>
            )
          })}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          <label>
            <span className={labelClass}>Meeting name</span>
            <input {...field("title")} type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Project sync" className={inputClass} />
          </label>
          <FieldError {...fieldError("title")} />
        </div>
        <label>
          <span className={labelClass}>Place (optional)</span>
          <input type="text" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Library, first floor" className={inputClass} />
        </label>
      </div>

      <div className="flex justify-end">
        <Button type="submit" className="max-sm:w-full" disabled={submitting}>
          {submitting ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
          Create meeting
        </Button>
      </div>
    </form>
    </SurfaceCard>
  )
}
