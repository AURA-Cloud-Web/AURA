"use client"

import { useEffect, useRef, useState } from "react"
import { Loader2, Search, X } from "lucide-react"
import { flushSync } from "react-dom"
import { useSession } from "next-auth/react"
import { ErrorNotice, SurfaceCard } from "@/components/ui/aura-primitives"
import { choiceClass, inputClass, labelClass } from "@/components/ui/fields"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { chatStorageScope } from "@/lib/auth/chat-storage"
import { draftKey, useFormDraft } from "@/lib/draft"
import { shortDay } from "@/lib/labels"
import type {
  AppointmentRecord,
  DirectoryParticipant,
  FacultyAvailabilityResponse,
  FacultyAvailabilitySlot,
} from "@/lib/chat-types"
import type { CreateBookingInput } from "@/hooks/use-calendar-bookings"

const STEPS = ["Who do you want to meet?", "When suits you?", "What is it about?"] as const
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
        setFormError("No professor matches that. Check the spelling, or try the last name only.")
      }
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not search the directory. Try again.")
    } finally {
      setSearching(false)
    }
  }

  const slotRequest = useRef(0)
  const invalidateSlots = () => {
    slotRequest.current++
    setLoadingSlots(false)
    setAvailability(null)
    setSelectedSlot(null)
  }

  const handleLoadSlots = async (faculty = selectedFaculty) => {
    if (!faculty || !show({ date: !date ? "Pick a date." : undefined })) return
    invalidateSlots()
    const request = slotRequest.current
    setLoadingSlots(true)
    setFormError(null)
    setSelectedSlot(null)
    try {
      const res = await onFetchAvailability(faculty.erp_id, { date, duration_minutes: duration })
      if (request === slotRequest.current) setAvailability(res)
    } catch (err) {
      if (request !== slotRequest.current) return
      setFormError(err instanceof Error ? err.message : "Could not load the free times. Try again.")
      setAvailability(null)
    } finally {
      if (request === slotRequest.current) setLoadingSlots(false)
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    // Enter in the search box searches, and in the date box looks up that day.
    if (step === 0) return void handleSearch()
    if (step === 1) return void handleLoadSlots()
    setFormError(null)
    if (!show({
      faculty: !selectedFaculty ? "Choose a professor." : undefined,
      slot: selectedFaculty && !selectedSlot ? "Choose a time." : undefined,
      title: title.trim().length < 2 ? "Say in a few words what it is about." : undefined,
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
    <SurfaceCard padding="lg">
    <form noValidate onChange={clearEdited} onSubmit={(e) => void handleSubmit(e)} className="space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold tracking-tight text-foreground">Book a professor</h3>
          <p ref={heading} tabIndex={-1} className="mt-0.5 text-sm text-aura-slate outline-none">
            Step {step + 1} of {STEPS.length}: {STEPS[step]}
          </p>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close" className="-mr-2 -mt-1">
          <X aria-hidden="true" />
        </Button>
      </div>

      {step > 0 && selectedFaculty ? (
        <p className="rounded-xl bg-muted px-3.5 py-2.5 text-sm text-aura-navy-soft">
          With <span className="font-semibold text-foreground">{selectedFaculty.full_name}</span>
          {step > 1 && selectedSlot
            ? ` on ${shortDay(selectedSlot.start_at)}, ${selectedSlot.start_time}–${selectedSlot.end_time}`
            : ""}
        </p>
      ) : null}

      {formError ? <ErrorNotice>{formError}</ErrorNotice> : null}

      {step === 0 ? (
        <div>
          <div className="flex gap-2">
            <input
              {...field("faculty")}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Name, initials or email"
              aria-label="Search faculty"
              className={`${inputClass} min-w-0 flex-1`}
            />
            <Button variant="outline" disabled={searching} onClick={() => void handleSearch()}>
              {searching ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Search aria-hidden="true" />}
              Search
            </Button>
          </div>
          <FieldError {...fieldError("faculty")} />
          {facultyResults.length > 0 ? (
            <ul className="mt-3 divide-y divide-border overflow-hidden rounded-xl border border-border">
              {facultyResults.map((fac) => (
                <li key={fac.erp_id}>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedFaculty(fac)
                      invalidateSlots()
                      clear("faculty")
                      goTo(1)
                      void handleLoadSlots(fac)
                    }}
                    className={`flex w-full items-baseline justify-between gap-3 px-3.5 py-3 text-left transition-colors hover:bg-accent ${
                      selectedFaculty?.erp_id === fac.erp_id ? "bg-accent" : ""
                    }`}
                  >
                    <span className="text-sm font-medium text-foreground">{fac.full_name}</span>
                    {fac.department ? <span className="shrink-0 text-xs text-quiet">{fac.department}</span> : null}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {step === 1 && selectedFaculty ? (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-[1fr_1fr_auto]">
            <div>
              <label>
                <span className={labelClass}>Date</span>
                <input {...field("date")} type="date" value={date} onChange={(e) => { invalidateSlots(); setDate(e.target.value) }} className={inputClass} />
              </label>
              <FieldError {...fieldError("date")} />
            </div>
            <label>
              <span className={labelClass}>How long</span>
              <select value={duration} onChange={(e) => { invalidateSlots(); setDuration(Number(e.target.value)) }} className={inputClass}>
                {[15, 20, 30, 45, 60].map((minutes) => <option key={minutes} value={minutes}>{minutes} minutes</option>)}
              </select>
            </label>
            <Button
              variant="outline"
              className="self-end max-sm:col-span-2"
              disabled={loadingSlots}
              {...choice("slot")}
              onClick={() => void handleLoadSlots()}
            >
              {loadingSlots ? "Checking…" : "Show free times"}
            </Button>
          </div>
          <FieldError {...fieldError("slot")} />

          {availability?.warnings.map((warning, index) => (
            <p key={index} className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">{warning}</p>
          ))}
          {availability && availability.slots.length === 0 ? (
            <p className="rounded-xl bg-muted px-3.5 py-3 text-sm text-aura-slate">
              No free times on {shortDay(date)}. Try another day. Only office hours the professor has set are shown.
            </p>
          ) : null}
          {availability && availability.slots.length > 0 ? (
            <div>
              <p className={labelClass}>Free on {shortDay(date)}</p>
              <div className="flex flex-wrap gap-2">
                {availability.slots.map((slot) => (
                  <button
                    key={slot.start_at}
                    type="button"
                    onClick={() => {
                      setSelectedSlot(slot)
                      clear("slot")
                      goTo(2)
                    }}
                    className={`${choiceClass(selectedSlot?.start_at === slot.start_at)} text-left`}
                  >
                    <span className="block tabular-nums">{slot.start_time} – {slot.end_time}</span>
                    {slot.location ? <span className="block text-xs font-normal text-quiet">{slot.location}</span> : null}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {step === 2 ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label>
              <span className={labelClass}>Topic</span>
              <input {...field("title")} type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="BTP milestone review" className={inputClass} />
            </label>
            <FieldError {...fieldError("title")} />
          </div>
          <label>
            <span className={labelClass}>Place (optional)</span>
            <input type="text" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Cabin 214, or online" className={inputClass} />
          </label>
          <label className="sm:col-span-2">
            <span className={labelClass}>Note for the professor (optional)</span>
            <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What you want to discuss" className={inputClass} />
          </label>
        </div>
      ) : null}

      {step > 0 ? (
        <div className="flex justify-between gap-2">
          <Button variant="ghost" onClick={() => goTo(step - 1)}>Back</Button>
          {step === 2 ? (
            <Button type="submit" className="max-sm:flex-1" disabled={submitting}>
              {submitting ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
              Send request
            </Button>
          ) : null}
        </div>
      ) : null}
    </form>
    </SurfaceCard>
  )
}
