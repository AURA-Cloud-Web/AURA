"use client"

import { useEffect, useRef, useState } from "react"
import { AlertTriangle, ArrowLeft, CalendarCheck, Loader2, Search, UserCheck } from "lucide-react"
import { flushSync } from "react-dom"
import { useSession } from "next-auth/react"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { chatStorageScope } from "@/lib/auth/chat-storage"
import { draftKey, useFormDraft } from "@/lib/draft"
import { cn } from "@/lib/utils"
import type {
  AppointmentRecord,
  DirectoryParticipant,
  FacultyAvailabilityResponse,
  FacultyAvailabilitySlot,
} from "@/lib/chat-types"
import type { CreateBookingInput } from "@/hooks/use-calendar-bookings"

const STEPS = ["Who", "When", "What it is about"] as const
const EMPTY_DETAILS = { title: "", description: "", location: "" }

interface BookingProposalFormProps {
  submitting: boolean
  onSearchDirectory: (query: string, role?: "faculty" | "student" | "all") => Promise<DirectoryParticipant[]>
  onFetchAvailability: (
    facultyId: string,
    opts: { date?: string; duration_minutes?: number },
  ) => Promise<FacultyAvailabilityResponse>
  onSubmitBooking: (input: CreateBookingInput) => Promise<AppointmentRecord | null>
  onClose: () => void
}

function defaultDateValue(): string {
  const d = new Date(Date.now() + 24 * 60 * 60 * 1000)
  return d.toISOString().slice(0, 10)
}

export function BookingProposalForm({
  submitting,
  onSearchDirectory,
  onFetchAvailability,
  onSubmitBooking,
  onClose,
}: BookingProposalFormProps) {
  const { data: session } = useSession()
  const [step, setStep] = useState(0)
  const heading = useRef<HTMLParagraphElement>(null)
  const [query, setQuery] = useState("")
  const [searching, setSearching] = useState(false)
  const [facultyResults, setFacultyResults] = useState<DirectoryParticipant[]>([])
  const [selectedFaculty, setSelectedFaculty] = useState<DirectoryParticipant | null>(null)
  const [date, setDate] = useState(defaultDateValue)
  const [duration, setDuration] = useState(30)
  const [loadingSlots, setLoadingSlots] = useState(false)
  const [availability, setAvailability] = useState<FacultyAvailabilityResponse | null>(null)
  const [selectedSlot, setSelectedSlot] = useState<FacultyAvailabilitySlot | null>(null)
  const [title, setTitle] = useState("")
  const [description, setDescription] = useState("")
  const [location, setLocation] = useState("")
  // Only the words. The person and the time are picked again, because a slot may have gone.
  useFormDraft(
    draftKey(chatStorageScope(session?.user), "appointment"),
    { title, description, location }, EMPTY_DETAILS,
    (saved) => {
      setTitle(saved.title)
      setDescription(saved.description)
      setLocation(saved.location)
    },
  )
  const [formError, setFormError] = useState<string | null>(null)
  const { show, clear, clearEdited, field, choice, error: fieldError } = useFieldErrors<"faculty" | "date" | "slot" | "title">()

  // The button that was pressed is gone after a step, so the keyboard goes to the new one.
  const firstStep = useRef(true)
  useEffect(() => {
    if (firstStep.current) firstStep.current = false
    else heading.current?.focus()
  }, [step])

  const goTo = (next: number) => {
    setFormError(null)
    setStep(next)
  }

  const handleSearch = async () => {
    setSearching(true)
    setFormError(null)
    try {
      const results = await onSearchDirectory(query, "faculty")
      setFacultyResults(results)
      if (results.length === 0) {
        setFormError("No matching faculty found in the university directory.")
      }
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Failed to search faculty directory.")
    } finally {
      setSearching(false)
    }
  }

  const handleLoadSlots = async (faculty = selectedFaculty) => {
    if (!faculty || !show({ date: !date ? "Pick a date." : undefined })) return
    setLoadingSlots(true)
    setFormError(null)
    setSelectedSlot(null)
    try {
      const res = await onFetchAvailability(faculty.erp_id, { date, duration_minutes: duration })
      setAvailability(res)
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not load faculty availability.")
      setAvailability(null)
    } finally {
      setLoadingSlots(false)
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    // Enter in the search box searches, and in the date box looks up that day.
    if (step === 0) return void handleSearch()
    if (step === 1) return void handleLoadSlots()
    setFormError(null)
    if (!show({
      faculty: !selectedFaculty ? "Please select a faculty member." : undefined,
      slot: selectedFaculty && !selectedSlot ? "Please select an available slot." : undefined,
      title: title.trim().length < 2 ? "Enter a brief meeting topic or title." : undefined,
    }) || !selectedFaculty || !selectedSlot) return
    const created = await onSubmitBooking({
      booking_type: "faculty_appointment",
      title: title.trim(),
      description: description.trim() || undefined,
      host_erp_id: selectedFaculty.erp_id,
      participant_erp_ids: [selectedFaculty.erp_id],
      start_at: selectedSlot.start_at,
      end_at: selectedSlot.end_at,
      duration_minutes: selectedSlot.duration_minutes,
      location: location.trim() || selectedSlot.location || undefined,
    })
    if (!created) return
    flushSync(() => { setTitle(""); setDescription(""); setLocation("") })
    onClose()
  }

  return (
    <form
      noValidate
      onChange={clearEdited}
      onSubmit={(e) => void handleSubmit(e)}
      className="rounded-2xl border border-blue-200 bg-card/85 p-5 space-y-4"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-bold text-foreground">
          <CalendarCheck className="size-4 text-aura-cobalt" />
          Book Faculty Appointment
        </h3>
        <button type="button" onClick={onClose} className="text-xs text-aura-slate hover:text-foreground">
          Close
        </button>
      </div>

      <p ref={heading} tabIndex={-1} className="text-xs text-aura-slate outline-none">
        Step {step + 1} of {STEPS.length}: <span className="font-semibold text-aura-navy-soft">{STEPS[step]}</span>
        {step > 0 && selectedFaculty ? ` · ${selectedFaculty.full_name}` : ""}
        {step > 1 && selectedSlot ? ` · ${selectedSlot.start_at.slice(0, 10)}, ${selectedSlot.start_time} – ${selectedSlot.end_time}` : ""}
      </p>

      {formError ? (
        <div role="alert" className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          <span>{formError}</span>
        </div>
      ) : null}

      {step === 0 ? (
      <div>
      <div className="flex flex-wrap gap-2">
        <input
          {...field("faculty")}
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search faculty by name, initials, or email…"
          aria-label="Search faculty"
          className="min-w-0 flex-1 rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet"
        />
        <button
          type="button"
          disabled={searching}
          onClick={() => void handleSearch()}
          className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs font-medium text-aura-navy-soft hover:bg-aura-surface-muted disabled:opacity-50"
        >
          {searching ? <Loader2 className="size-3.5 animate-spin" /> : <Search className="size-3.5" />}
          Find Faculty
        </button>
      </div>
      <FieldError {...fieldError("faculty")} />
      </div>
      ) : null}

      {step === 0 && facultyResults.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {facultyResults.map((fac) => {
            const active = selectedFaculty?.erp_id === fac.erp_id
            return (
              <button
                key={fac.erp_id}
                type="button"
                onClick={() => {
                  setSelectedFaculty(fac)
                  setAvailability(null)
                  clear("faculty")
                  goTo(1)
                  void handleLoadSlots(fac)
                }}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs transition-colors",
                  active
                    ? "border-aura-cobalt bg-accent text-aura-cobalt"
                    : "border-border bg-aura-surface-subtle text-aura-navy-soft hover:text-foreground",
                )}
              >
                <UserCheck className="size-3.5" />
                <span>{fac.full_name}</span>
                {fac.department ? <span className="text-[10px] text-aura-slate">({fac.department})</span> : null}
              </button>
            )
          })}
        </div>
      ) : null}

      {step === 1 && selectedFaculty ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="text-xs">
            <label>
              <span className="mb-1 block font-semibold text-aura-navy-soft">Date</span>
              <input {...field("date")} type="date" value={date} onChange={(e) => setDate(e.target.value)} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
            </label>
            <FieldError {...fieldError("date")} />
          </div>
          <label className="text-xs">
            <span className="mb-1 block font-semibold text-aura-navy-soft">Duration (min)</span>
            <select value={duration} onChange={(e) => setDuration(Number(e.target.value))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground">
              <option value={15}>15 min</option>
              <option value={20}>20 min</option>
              <option value={30}>30 min</option>
              <option value={45}>45 min</option>
              <option value={60}>60 min</option>
            </select>
          </label>
          <div className="flex items-end">
            <button
              type="button"
              disabled={loadingSlots}
              {...choice("slot")}
              onClick={() => void handleLoadSlots()}
              className="w-full rounded-xl border border-blue-300 bg-accent px-3 py-2 text-xs font-semibold text-aura-cobalt hover:bg-accent disabled:opacity-50"
            >
              {loadingSlots ? "Checking…" : "Check Availability"}
            </button>
          </div>
          <div className="sm:col-span-3 empty:hidden"><FieldError {...fieldError("slot")} /></div>
        </div>
      ) : null}

      {step === 1 && availability ? (
        <div className="space-y-2.5 rounded-xl border border-border bg-aura-surface-subtle p-3.5">
          {availability.warnings.length > 0 ? (
            <div className="space-y-1 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-800">
              {availability.warnings.map((w, i) => (
                <p key={i} className="flex items-start gap-1.5">
                  <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                  <span>{w}</span>
                </p>
              ))}
            </div>
          ) : null}

          {availability.slots.length === 0 ? (
            <p className="text-xs text-aura-slate">
              No verified available slots found on {date}. AURA only shows confirmed office hours and verified open windows.
            </p>
          ) : (
            <div>
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-aura-slate">
                Available Slots ({availability.completeness})
              </p>
              <div className="flex flex-wrap gap-2">
                {availability.slots.map((slot) => {
                  const chosen = selectedSlot?.start_at === slot.start_at
                  return (
                    <button
                      key={slot.start_at}
                      type="button"
                      onClick={() => {
                        setSelectedSlot(slot)
                        clear("slot")
                        goTo(2)
                      }}
                      className={cn(
                        "rounded-lg border px-3 py-1.5 text-xs transition-colors",
                        chosen
                          ? "border-aura-cobalt bg-accent font-semibold text-aura-cobalt"
                          : "border-border bg-aura-surface-subtle text-aura-navy-soft hover:border-blue-300",
                      )}
                    >
                      {slot.start_time} – {slot.end_time}
                      {slot.location ? ` · ${slot.location}` : ""}
                    </button>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      ) : null}

      {step === 2 ? (
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="text-xs">
          <label>
            <span className="mb-1 block font-semibold text-aura-navy-soft">Appointment Topic</span>
            <input {...field("title")} type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. BTP Milestone Review" className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
          </label>
          <FieldError {...fieldError("title")} />
        </div>
        <label className="text-xs">
          <span className="mb-1 block font-semibold text-aura-navy-soft">Location (optional)</span>
          <input type="text" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="e.g. Faculty Cabin 214 or Online" className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
        </label>
        <label className="text-xs sm:col-span-2">
          <span className="mb-1 block font-semibold text-aura-navy-soft">Notes / Agenda (optional)</span>
          <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Context for your faculty mentor" className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
        </label>
      </div>
      ) : null}

      <div className="flex gap-2">
        {step > 0 ? (
          <button type="button" onClick={() => goTo(step - 1)} className="inline-flex items-center gap-1.5 rounded-xl border border-border px-4 py-2 text-xs text-aura-navy-soft">
            <ArrowLeft className="size-3.5" />
            Back
          </button>
        ) : null}
        {step === 2 ? (
        <button type="submit" disabled={submitting} className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-4 py-2 text-xs font-bold text-primary-foreground hover:bg-action-hover disabled:opacity-50">
          {submitting ? <Loader2 className="size-3.5 animate-spin" /> : <CalendarCheck className="size-3.5" />}
          Submit Proposal
        </button>
        ) : null}
        <button type="button" onClick={onClose} className="rounded-xl border border-border px-4 py-2 text-xs text-aura-navy-soft">Cancel</button>
      </div>
    </form>
  )
}
