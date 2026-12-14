import { NextResponse } from "next/server"
import { z } from "zod"
import { isValidIdSegment, proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const rsvpSchema = z.object({
  status: z.enum(["going", "interested", "declined"]),
  sync_to_calendar: z.boolean().optional(),
})

export async function POST(
  req: Request,
  { params }: { params: Promise<{ eventId: string }> },
) {
  const { eventId } = await params
  if (!isValidIdSegment(eventId)) {
    return NextResponse.json({ error: "Invalid event ID." }, { status: 400 })
  }

  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = rsvpSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid RSVP payload." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest(
    "POST",
    `/calendar/shared-events/${encodeURIComponent(eventId)}/rsvp`,
    {
      body: parsed.data,
      fallbackError: "Failed to update event RSVP.",
      signal: req.signal,
    },
  )
}
