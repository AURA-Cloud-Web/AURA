"use client"

import { useState } from "react"
import { AlertTriangle, CalendarCheck, Loader2, Search, UserCheck } from "lucide-react"
import { cn } from "@/lib/utils"
import type {
  AppointmentRecord,
  DirectoryParticipant,
  FacultyAvailabilityResponse,
  FacultyAvailabilitySlot,
} from "@/lib/chat-types"
import type { CreateBookingInput } from "@/hooks/use-calendar-bookings"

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
  const [formError, setFormError] = useState<string | null>(null)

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
    if (!faculty) {
      setFormError("Select a faculty member first.")
      return
    }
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
    if (!selectedFaculty) {
      setFormError("Please select a faculty member.")
      return
    }
    if (!selectedSlot) {
      setFormError("Please select an available slot.")
      return
    }
    if (title.trim().length < 2) {
      setFormError("Enter a brief meeting topic or title.")
      return
    }
    setFormError(null)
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
    if (created) onClose()
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="rounded-2xl border border-theme-yellow/30 bg-theme-gray/85 p-5 space-y-4"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-bold text-neutral-100">
          <CalendarCheck className="size-4 text-theme-yellow" />
          Book Faculty Appointment
        </h3>
        <button type="button" onClick={onClose} className="text-xs text-neutral-400 hover:text-neutral-200">
          Close
        </button>
      </div>

      {formError ? (
        <div role="alert" className="flex items-start gap-2 rounded-xl border border-theme-red/30 bg-theme-red/10 p-3 text-xs text-red-300">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          <span>{formError}</span>
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search faculty by name, initials, or email…"
          aria-label="Search faculty"
          className="min-w-0 flex-1 rounded-xl border border-theme-gray-light bg-theme-black/50 px-3 py-2 text-xs text-neutral-100 placeholder:text-neutral-500"
        />
        <button
          type="button"
          disabled={searching}
          onClick={() => void handleSearch()}
          className="inline-flex items-center gap-1.5 rounded-xl border border-theme-gray-light bg-theme-black/40 px-3 py-2 text-xs font-medium text-neutral-200 hover:bg-theme-gray-light disabled:opacity-50"
        >
          {searching ? <Loader2 className="size-3.5 animate-spin" /> : <Search className="size-3.5" />}
          Find Faculty
        </button>
      </div>

      {facultyResults.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {facultyResults.map((fac) => {
            const active = selectedFaculty?.erp_id === fac.erp_id
            return (
              <button
                key={fac.erp_id}
                type="button"
                onClick={() => {
                  setSelectedFaculty(fac)
                  void handleLoadSlots(fac)
                }}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs transition-colors",
                  active
                    ? "border-theme-yellow/50 bg-theme-yellow/15 text-theme-yellow"
                    : "border-theme-gray-light bg-theme-black/35 text-neutral-300 hover:text-white",
                )}
              >
                <UserCheck className="size-3.5" />
                <span>{fac.full_name}</span>
                {fac.department ? <span className="text-[10px] text-neutral-400">({fac.department})</span> : null}
              </button>
            )
          })}
        </div>
      ) : null}

      {selectedFaculty ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="text-xs">
            <span className="mb-1 block font-semibold text-neutral-300">Date</span>
            <input type="date" value={date} onChange={(e) => setDate(e.target.value)} className="w-full rounded-xl border border-theme-gray-light bg-theme-black/50 px-3 py-2 text-xs text-neutral-100" />
          </label>
          <label className="text-xs">
            <span className="mb-1 block font-semibold text-neutral-300">Duration (min)</span>
            <select value={duration} onChange={(e) => setDuration(Number(e.target.value))} className="w-full rounded-xl border border-theme-gray-light bg-theme-black/50 px-3 py-2 text-xs text-neutral-100">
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
              onClick={() => void handleLoadSlots()}
              className="w-full rounded-xl border border-theme-yellow/40 bg-theme-yellow/10 px-3 py-2 text-xs font-semibold text-theme-yellow hover:bg-theme-yellow/20 disabled:opacity-50"
            >
              {loadingSlots ? "Checking…" : "Check Availability"}
            </button>
          </div>
        </div>
      ) : null}

      {availability ? (
        <div className="space-y-2.5 rounded-xl border border-theme-gray-light bg-theme-black/30 p-3.5">
          {availability.warnings.length > 0 ? (
            <div className="space-y-1 rounded-lg border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-200">
              {availability.warnings.map((w, i) => (
                <p key={i} className="flex items-start gap-1.5">
                  <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                  <span>{w}</span>
                </p>
              ))}
            </div>
          ) : null}

          {availability.slots.length === 0 ? (
            <p className="text-xs text-neutral-400">
              No verified available slots found on {date}. AURA only shows confirmed office hours and verified open windows.
            </p>
          ) : (
            <div>
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
                Available Slots ({availability.completeness})
              </p>
              <div className="flex flex-wrap gap-2">
                {availability.slots.map((slot) => {
                  const chosen = selectedSlot?.start_at === slot.start_at
                  return (
                    <button
                      key={slot.start_at}
                      type="button"
                      onClick={() => setSelectedSlot(slot)}
                      className={cn(
                        "rounded-lg border px-3 py-1.5 text-xs transition-colors",
                        chosen
                          ? "border-theme-yellow bg-theme-yellow/20 font-semibold text-theme-yellow"
                          : "border-theme-gray-light bg-theme-black/40 text-neutral-200 hover:border-theme-yellow/40",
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

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="text-xs">
          <span className="mb-1 block font-semibold text-neutral-300">Appointment Topic</span>
          <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. BTP Milestone Review" className="w-full rounded-xl border border-theme-gray-light bg-theme-black/50 px-3 py-2 text-xs text-neutral-100 placeholder:text-neutral-500" />
        </label>
        <label className="text-xs">
          <span className="mb-1 block font-semibold text-neutral-300">Location (optional)</span>
          <input type="text" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="e.g. Faculty Cabin 214 or Online" className="w-full rounded-xl border border-theme-gray-light bg-theme-black/50 px-3 py-2 text-xs text-neutral-100 placeholder:text-neutral-500" />
        </label>
        <label className="text-xs sm:col-span-2">
          <span className="mb-1 block font-semibold text-neutral-300">Notes / Agenda (optional)</span>
          <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Context for your faculty mentor" className="w-full rounded-xl border border-theme-gray-light bg-theme-black/50 px-3 py-2 text-xs text-neutral-100 placeholder:text-neutral-500" />
        </label>
      </div>

      <div className="flex gap-2">
        <button type="submit" disabled={submitting || !selectedSlot} className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow px-4 py-2 text-xs font-bold text-black disabled:opacity-50">
          {submitting ? <Loader2 className="size-3.5 animate-spin" /> : <CalendarCheck className="size-3.5" />}
          Submit Proposal
        </button>
        <button type="button" onClick={onClose} className="rounded-xl border border-theme-gray-light px-4 py-2 text-xs text-neutral-300">Cancel</button>
      </div>
    </form>
  )
}
