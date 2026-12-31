import { idempotencyHeader, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import type {
  AppointmentRecord,
  BookingAuditEntry,
  BookingType,
  DirectoryParticipant,
  FacultyAvailabilityResponse,
  GroupSlotCandidate,
} from "@/lib/chat-types"

export type BookingLifecycleAction = "confirm" | "reschedule" | "cancel" | "decline"

export interface CreateBookingInput {
  booking_type: BookingType
  title: string
  description?: string
  host_erp_id?: string
  participant_erp_ids?: string[]
  optional_erp_ids?: string[]
  start_at: string
  end_at?: string
  duration_minutes?: number
  location?: string
  create_meet_link?: boolean
  idempotency_key?: string
}

export interface BookingActionPayload {
  revision?: number
  reason?: string
  start_at?: string
  end_at?: string
  duration_minutes?: number
  location?: string
}

export interface FindCommonSlotsInput {
  participant_erp_ids: string[]
  optional_erp_ids?: string[]
  date?: string
  start_date?: string
  end_date?: string
  start_at?: string
  end_at?: string
  duration_minutes: number
  preferred_period?: "morning" | "afternoon" | "evening" | "any"
  limit?: number
  include_google_calendar?: boolean
}

export async function readApiErrorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const data = (await res.json()) as { error?: string; detail?: string }
    if (typeof data?.error === "string" && data.error) return data.error
    if (typeof data?.detail === "string" && data.detail) return data.detail
  } catch {
    // ignore non-JSON body
  }
  return fallback
}

export async function searchCalendarDirectory(
  query: string,
  role: "faculty" | "student" | "all" = "all",
): Promise<DirectoryParticipant[]> {
  const qs = new URLSearchParams()
  if (query.trim()) qs.set("q", query.trim())
  qs.set("role", role)
  qs.set("limit", "15")
  const res = await fetch(`/api/calendar/directory/search?${qs.toString()}`, { cache: "no-store" })
  if (!res.ok) {
    throw new Error(await readApiErrorMessage(res, "Failed to search university directory."))
  }
  const raw = (await res.json()) as
    | DirectoryParticipant[]
    | { results?: DirectoryParticipant[]; participants?: DirectoryParticipant[] }
  return Array.isArray(raw) ? raw : (raw.results ?? raw.participants ?? [])
}

export async function fetchFacultyAvailabilitySlots(
  facultyId: string,
  opts: { date?: string; start_date?: string; end_date?: string; duration_minutes?: number },
): Promise<FacultyAvailabilityResponse> {
  const qs = new URLSearchParams()
  if (opts.date) qs.set("date", opts.date)
  if (opts.start_date) qs.set("start_date", opts.start_date)
  if (opts.end_date) qs.set("end_date", opts.end_date)
  if (opts.duration_minutes !== undefined) qs.set("duration_minutes", String(opts.duration_minutes))
  const res = await fetch(
    `/api/calendar/availability/faculty/${encodeURIComponent(facultyId)}?${qs.toString()}`,
    { cache: "no-store" },
  )
  if (!res.ok) {
    throw new Error(await readApiErrorMessage(res, "Failed to load faculty availability."))
  }
  return (await res.json()) as FacultyAvailabilityResponse
}

export async function findCommonMeetingSlots(
  input: FindCommonSlotsInput,
): Promise<{ candidates: GroupSlotCandidate[]; completeness?: string; warnings?: string[] }> {
  const res = await fetch("/api/calendar/availability/common-slots", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  })
  if (!res.ok) {
    throw new Error(await readApiErrorMessage(res, "Failed to find common meeting slots."))
  }
  const data = (await res.json()) as {
    candidates?: GroupSlotCandidate[]
    slots?: GroupSlotCandidate[]
    completeness?: string
    warnings?: string[]
  }
  return {
    candidates: data.candidates ?? data.slots ?? [],
    completeness: data.completeness,
    warnings: data.warnings ?? [],
  }
}

export async function createCalendarBooking(input: CreateBookingInput): Promise<AppointmentRecord> {
  const key = input.idempotency_key ?? idempotencyKey("booking", input)
  const res = await fetch("/api/calendar/bookings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...input, idempotency_key: key }),
  })
  if (!res.ok) {
    throw new Error(await readApiErrorMessage(res, "Failed to submit booking request."))
  }
  const created = (await res.json()) as AppointmentRecord
  settleIdempotencyKey(key)
  return created
}

export async function changeCalendarBooking(
  bookingId: string,
  action: BookingLifecycleAction,
  payload?: BookingActionPayload,
): Promise<AppointmentRecord> {
  const key = idempotencyKey(`booking/${bookingId}/${action}`, payload)
  const res = await fetch(`/api/calendar/bookings/${encodeURIComponent(bookingId)}/action`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...idempotencyHeader(key) },
    body: JSON.stringify({ action, ...payload }),
  })
  if (!res.ok) {
    throw new Error(await readApiErrorMessage(res, `Failed to ${action} booking.`))
  }
  const changed = (await res.json()) as AppointmentRecord
  settleIdempotencyKey(key)
  return changed
}

export async function fetchBookingAuditLog(bookingId: string): Promise<BookingAuditEntry[]> {
  const res = await fetch(`/api/calendar/bookings/${encodeURIComponent(bookingId)}/audit`, {
    cache: "no-store",
  })
  if (!res.ok) {
    throw new Error(await readApiErrorMessage(res, "Failed to load audit log."))
  }
  const raw = (await res.json()) as
    | BookingAuditEntry[]
    | { audit_log?: BookingAuditEntry[]; entries?: BookingAuditEntry[]; history?: BookingAuditEntry[] }
  const items = Array.isArray(raw) ? raw : (raw.audit_log ?? raw.entries ?? raw.history ?? [])
  return items.map((entry) => ({
    ...entry,
    audit_id: entry.audit_id ?? entry.id,
  }))
}
