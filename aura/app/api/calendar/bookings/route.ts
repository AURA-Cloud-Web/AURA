import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const listQuerySchema = z.object({
  status: z.string().trim().max(64).optional(),
  booking_type: z.enum(["faculty_appointment", "group_meeting", "office_hours", "advising"]).optional(),
  from_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).optional(),
  to_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).optional(),
  limit: z.coerce.number().int().min(1).max(200).optional(),
  offset: z.coerce.number().int().min(0).optional(),
})

const createBookingSchema = z.object({
  booking_type: z.enum(["faculty_appointment", "group_meeting", "office_hours", "advising"]).default("faculty_appointment"),
  title: z.string().trim().min(2).max(200),
  description: z.string().max(2000).optional(),
  host_erp_id: z.string().trim().min(1).max(64).optional(),
  host_query: z.string().trim().min(1).max(128).optional(),
  participant_erp_ids: z.array(z.string().trim().min(1).max(64)).max(30).optional(),
  optional_erp_ids: z.array(z.string().trim().min(1).max(64)).max(30).optional(),
  start_at: z.string().min(10).max(64),
  end_at: z.string().min(10).max(64).optional(),
  duration_minutes: z.number().int().min(5).max(480).optional(),
  timezone: z.string().trim().min(1).max(64).optional(),
  location: z.string().max(256).optional(),
  create_meet_link: z.boolean().optional(),
  proposal_only: z.boolean().optional(),
  sync_to_google: z.boolean().optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
})

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const parsed = listQuerySchema.safeParse({
    status: searchParams.get("status") ?? undefined,
    booking_type: searchParams.get("booking_type") ?? undefined,
    from_date: searchParams.get("from_date") ?? undefined,
    to_date: searchParams.get("to_date") ?? undefined,
    limit: searchParams.get("limit") ?? undefined,
    offset: searchParams.get("offset") ?? undefined,
  })
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid bookings query." },
      { status: 400 },
    )
  }

  const qs = new URLSearchParams()
  if (parsed.data.status) qs.set("status", parsed.data.status)
  if (parsed.data.booking_type) qs.set("booking_type", parsed.data.booking_type)
  if (parsed.data.from_date) qs.set("from_date", parsed.data.from_date)
  if (parsed.data.to_date) qs.set("to_date", parsed.data.to_date)
  if (parsed.data.limit !== undefined) qs.set("limit", String(parsed.data.limit))
  if (parsed.data.offset) qs.set("offset", String(parsed.data.offset))

  const query = qs.toString()
  return proxyCalendarRequest("GET", `/calendar/bookings${query ? `?${query}` : ""}`, {
    fallbackError: "Failed to load bookings.",
    signal: req.signal,
  })
}

export async function POST(req: Request) {
  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = createBookingSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid booking request." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest("POST", "/calendar/bookings", {
    body: parsed.data,
    fallbackError: "Failed to create booking proposal.",
    signal: req.signal,
  })
}
