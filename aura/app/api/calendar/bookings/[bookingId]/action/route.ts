import { NextResponse } from "next/server"
import { z } from "zod"
import { isValidIdSegment, proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"
import { forwardIdempotencyKey } from "@/lib/api/idempotency"

const bookingActionSchema = z.object({
  action: z.enum(["confirm", "reschedule", "cancel", "decline"]),
  revision: z.number().int().nonnegative().optional(),
  expected_revision: z.number().int().nonnegative().optional(),
  idempotency_key: z.string().min(1).max(128).optional(),
  reason: z.string().max(500).optional(),
  notes: z.string().max(2000).optional(),
  start_at: z.string().min(10).max(64).optional(),
  new_start_at: z.string().min(10).max(64).optional(),
  end_at: z.string().min(10).max(64).optional(),
  new_end_at: z.string().min(10).max(64).optional(),
  duration_minutes: z.number().int().min(5).max(480).optional(),
  location: z.string().max(256).optional(),
  create_meet_link: z.boolean().optional(),
  sync_to_google: z.boolean().optional(),
})

export async function POST(
  req: Request,
  { params }: { params: Promise<{ bookingId: string }> },
) {
  const { bookingId } = await params
  if (!isValidIdSegment(bookingId)) {
    return NextResponse.json({ error: "Invalid booking ID." }, { status: 400 })
  }

  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = bookingActionSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid booking action." },
      { status: 400 },
    )
  }

  const { action, ...forwardBody } = parsed.data
  if (action === "reschedule" && !(forwardBody.start_at ?? forwardBody.new_start_at)) {
    return NextResponse.json(
      { error: "start_at is required when rescheduling a booking." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest(
    "POST",
    `/calendar/bookings/${encodeURIComponent(bookingId)}/${action}`,
    {
      body: Object.keys(forwardBody).length > 0 ? forwardBody : undefined,
      fallbackError: `Failed to ${action} booking.`,
      headers: forwardIdempotencyKey(req),
      signal: req.signal,
    },
  )
}
