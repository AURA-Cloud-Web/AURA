import { NextResponse } from "next/server"
import { z } from "zod"
import { isValidIdSegment, proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const patchAddParticipantSchema = z.union([
  z.string().trim().min(1).max(64),
  z.object({
    erp_id: z.string().trim().min(1).max(64),
    required: z.boolean().optional(),
  }),
])

const patchBookingSchema = z.object({
  title: z.string().trim().min(2).max(200).optional(),
  description: z.string().max(2000).nullish(),
  location: z.string().max(256).nullish(),
  start_at: z.string().min(10).max(64).optional(),
  end_at: z.string().min(10).max(64).optional(),
  duration_minutes: z.number().int().min(5).max(480).optional(),
  add_participants: z.array(patchAddParticipantSchema).max(20).optional(),
  add_participant_erp_ids: z.array(z.string().trim().min(1).max(64)).max(20).optional(),
  remove_participants: z.array(z.string().trim().min(1).max(64)).max(20).optional(),
  remove_participant_erp_ids: z.array(z.string().trim().min(1).max(64)).max(20).optional(),
  revision: z.number().int().nonnegative().optional(),
  expected_revision: z.number().int().nonnegative().optional(),
  status: z.enum(["confirmed", "cancelled"]).optional(),
})

export async function GET(
  req: Request,
  { params }: { params: Promise<{ bookingId: string }> },
) {
  const { bookingId } = await params
  if (!isValidIdSegment(bookingId)) {
    return NextResponse.json({ error: "Invalid booking ID." }, { status: 400 })
  }

  return proxyCalendarRequest("GET", `/calendar/bookings/${encodeURIComponent(bookingId)}`, {
    fallbackError: "Failed to load booking details.",
    signal: req?.signal,
  })
}

export async function PATCH(
  req: Request,
  { params }: { params: Promise<{ bookingId: string }> },
) {
  const { bookingId } = await params
  if (!isValidIdSegment(bookingId)) {
    return NextResponse.json({ error: "Invalid booking ID." }, { status: 400 })
  }

  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = patchBookingSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid booking update." },
      { status: 400 },
    )
  }

  const {
    add_participants,
    add_participant_erp_ids,
    remove_participants,
    remove_participant_erp_ids,
    ...rest
  } = parsed.data
  const normalizedAdd = add_participants ?? add_participant_erp_ids
  const normalizedRemove = remove_participants ?? remove_participant_erp_ids
  const payload = {
    ...rest,
    ...(normalizedAdd !== undefined ? { add_participants: normalizedAdd } : {}),
    ...(normalizedRemove !== undefined ? { remove_participants: normalizedRemove } : {}),
  }

  return proxyCalendarRequest("PATCH", `/calendar/bookings/${encodeURIComponent(bookingId)}`, {
    body: payload,
    fallbackError: "Failed to update booking.",
    signal: req.signal,
  })
}
