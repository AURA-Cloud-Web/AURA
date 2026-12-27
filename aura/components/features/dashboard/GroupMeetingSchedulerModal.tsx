"use client"

import { useState } from "react"
import { AlertTriangle, Check, Loader2, Search, Shield, Users, X } from "lucide-react"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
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

const AVAILABILITY_CHIP: Record<string, string> = {
  free: "border-emerald-200 bg-emerald-50 text-emerald-700",
  tentative: "border-amber-200 bg-amber-50 text-amber-800",
  busy: "border-red-200 bg-red-50 text-destructive",
  unknown: "border-neutral-600/40 bg-border/30 text-aura-slate",
}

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
      setFormError(err instanceof Error ? err.message : "Failed to search directory.")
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
      people: selected.length === 0 ? "Add at least one participant to find common slots." : undefined,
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
      setFormError(err instanceof Error ? err.message : "Could not compute common slots.")
    } finally {
      setFinding(false)
    }
  }

  const handleSchedule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!show({
      people: selected.length === 0 ? "Add at least one participant to find common slots." : undefined,
      slot: selected.length > 0 && !chosenSlot ? "Choose a ranked candidate slot first." : undefined,
      title: title.trim().length < 2 ? "Enter a meeting title." : undefined,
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
    <form
      noValidate
      onChange={clearEdited}
      onSubmit={(e) => void handleSchedule(e)}
      className="rounded-2xl border border-sky-200 bg-card/85 p-5 space-y-4"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-bold text-foreground">
          <Users className="size-4 text-sky-700" />
          Schedule Group Meeting
        </h3>
        <button type="button" onClick={onClose} className="text-xs text-aura-slate hover:text-foreground">
          Close
        </button>
      </div>

      <p className="flex items-center gap-1.5 text-[11px] text-aura-slate">
        <Shield className="size-3.5 shrink-0 text-sky-700" />
        Privacy protected: only Free, Busy, or Tentative status is checked — private calendar titles are never exposed.
      </p>

      {formError ? (
        <div role="alert" className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          <span>{formError}</span>
        </div>
      ) : null}

      <div>
      <div className="flex flex-wrap gap-2">
        <input
          {...field("people")}
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search students or faculty by name or email…"
          aria-label="Search participants"
          className="min-w-0 flex-1 rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet"
        />
        <button
          type="button"
          disabled={searching}
          onClick={() => void handleSearch()}
          className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-aura-navy-soft hover:bg-aura-surface-muted disabled:opacity-50"
        >
          {searching ? <Loader2 className="size-3.5 animate-spin" /> : <Search className="size-3.5" />}
          Search
        </button>
      </div>
      <FieldError {...fieldError("people")} />
      </div>

      {directory.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {directory.map((person) => (
            <div key={person.erp_id} className="inline-flex items-center gap-1 rounded-xl border border-border bg-aura-surface-subtle px-2.5 py-1 text-xs text-aura-navy-soft">
              <span>{person.full_name} ({person.role})</span>
              <button type="button" onClick={() => addParticipant(person, true)} className="rounded bg-accent px-1.5 py-0.5 text-[10px] font-semibold text-aura-cobalt hover:bg-blue-100">
                + Required
              </button>
              <button type="button" onClick={() => addParticipant(person, false)} className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-[10px] text-aura-navy-soft hover:text-foreground">
                + Optional
              </button>
            </div>
          ))}
        </div>
      ) : null}

      {selected.length > 0 ? (
        <div className="flex flex-wrap gap-1.5">
          {selected.map(({ person, required }) => (
            <span key={person.erp_id} className="inline-flex items-center gap-1.5 rounded-full border border-sky-200 bg-sky-50 px-2.5 py-1 text-xs text-foreground">
              <span>{person.full_name}</span>
              <span className="text-[10px] text-sky-700">{required ? "Required" : "Optional"}</span>
              <button
                type="button"
                aria-label={`Remove ${person.full_name}`}
                onClick={() => setSelected((prev) => prev.filter((p) => p.person.erp_id !== person.erp_id))}
                className="text-aura-slate hover:text-foreground"
              >
                <X className="size-3" />
              </button>
            </span>
          ))}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
        <div className="text-xs">
          <label>
            <span className="mb-1 block font-semibold text-aura-navy-soft">Date</span>
            <input {...field("date")} type="date" value={date} onChange={(e) => setDate(e.target.value)} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
          </label>
          <FieldError {...fieldError("date")} />
        </div>
        <label className="text-xs">
          <span className="mb-1 block font-semibold text-aura-navy-soft">Duration</span>
          <select value={duration} onChange={(e) => setDuration(Number(e.target.value))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground">
            <option value={30}>30 min</option>
            <option value={45}>45 min</option>
            <option value={60}>60 min</option>
            <option value={90}>90 min</option>
          </select>
        </label>
        <label className="text-xs">
          <span className="mb-1 block font-semibold text-aura-navy-soft">Time Window</span>
          <select value={period} onChange={(e) => setPeriod(e.target.value as typeof period)} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground">
            <option value="any">Any time</option>
            <option value="morning">Morning</option>
            <option value="afternoon">Afternoon</option>
            <option value="evening">Evening</option>
          </select>
        </label>
        <div className="flex items-end">
          <button {...choice("slot")} type="button" disabled={finding} onClick={() => void handleFindSlots()} className="w-full rounded-xl border border-aura-sky/40 bg-sky-50 px-3 py-2 text-xs font-semibold text-sky-700 hover:bg-aura-sky/20 disabled:opacity-50">
            {finding ? "Finding…" : "Find Common Slots"}
          </button>
        </div>
        <div className="sm:col-span-4 empty:hidden"><FieldError {...fieldError("slot")} /></div>
      </div>

      {warnings.length > 0 ? (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-800">
          {warnings.map((w, i) => <p key={i}>{w}</p>)}
        </div>
      ) : null}

      {candidates.length > 0 ? (
        <div className="space-y-2">
          {candidates.map((cand) => {
            const active = chosenSlot?.start_at === cand.start_at
            return (
              <button
                key={cand.start_at}
                type="button"
                onClick={() => {
                  setChosenSlot(cand)
                  clear("slot")
                }}
                className={cn(
                  "flex w-full flex-col gap-1.5 rounded-xl border p-3 text-left text-xs transition-colors",
                  active
                    ? "border-aura-cobalt bg-accent"
                    : "border-border bg-aura-surface-subtle hover:border-aura-border-strong",
                )}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-foreground">
                    {cand.date} · {cand.start_time}–{cand.end_time} ({cand.duration_minutes}m)
                  </span>
                  <span className="text-[11px] font-medium text-aura-cobalt">
                    {cand.available_count}/{cand.total_count} available · Score {Math.round(cand.score)}
                  </span>
                </div>
                {cand.rank_reasons.length > 0 ? (
                  <p className="text-[11px] text-aura-slate">{cand.rank_reasons.join(" · ")}</p>
                ) : null}
                {cand.participant_availability && cand.participant_availability.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {cand.participant_availability.map((pa) => {
                      const availState = pa.availability_state ?? pa.state ?? "unknown"
                      const displayName = pa.name ?? pa.display_name ?? pa.erp_id
                      return (
                        <span key={pa.erp_id} className={cn("rounded-full border px-2 py-0.5 text-[10px]", AVAILABILITY_CHIP[availState] ?? AVAILABILITY_CHIP.unknown)}>
                          {displayName}: {availState}
                        </span>
                      )
                    })}
                  </div>
                ) : null}
              </button>
            )
          })}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <input {...field("title")} type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Group meeting title" aria-label="Group meeting title" className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
          <FieldError {...fieldError("title")} />
        </div>
        <input type="text" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Location or room (optional)" aria-label="Meeting location" className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
      </div>

      <button type="submit" disabled={submitting} className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-4 py-2 text-xs font-bold text-primary-foreground hover:bg-action-hover disabled:opacity-50">
        {submitting ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
        Create Group Meeting
      </button>
    </form>
  )
}
