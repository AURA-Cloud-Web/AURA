import { NextResponse } from "next/server"
import { z } from "zod"
import { isValidIdSegment, proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const SHARED_EVENT_STATUS_MAP: Record<string, "ACTIVE" | "UPDATED" | "CANCELLED"> = {
  scheduled: "ACTIVE",
  active: "ACTIVE",
  ACTIVE: "ACTIVE",
  updated: "UPDATED",
  UPDATED: "UPDATED",
  cancelled: "CANCELLED",
  CANCELLED: "CANCELLED",
}

const patchSharedEventSchema = z.object({
  title: z.string().trim().min(2).max(200).optional(),
  description: z.string().max(2000).nullish(),
  category: z.string().trim().min(1).max(64).optional(),
  event_type: z.string().trim().min(1).max(64).optional(),
  visibility: z.enum(["university", "department", "cohort", "invite_only"]).optional(),
  visibility_scope: z.enum(["university", "department", "cohort", "invite_only"]).optional(),
  department: z.string().max(128).nullish(),
  target_year: z.number().int().min(1).max(6).nullish(),
  target_sem: z.number().int().min(1).max(12).nullish(),
  target_sec: z.string().trim().min(1).max(16).nullish(),
  start_at: z.string().min(10).max(64).optional(),
  end_at: z.string().min(10).max(64).optional(),
  timezone: z.string().trim().min(1).max(64).optional(),
  location: z.string().max(256).nullish(),
  meeting_link: z.string().max(1024).nullish(),
  status: z.enum(["scheduled", "cancelled", "active", "updated", "ACTIVE", "UPDATED", "CANCELLED"]).optional(),
})

export async function PATCH(
  req: Request,
  { params }: { params: Promise<{ eventId: string }> },
) {
  const { eventId } = await params
  if (!isValidIdSegment(eventId)) {
    return NextResponse.json({ error: "Invalid event ID." }, { status: 400 })
  }

  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = patchSharedEventSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid event update payload." },
      { status: 400 },
    )
  }

  const forwardBody = {
    ...parsed.data,
    ...(parsed.data.status ? { status: SHARED_EVENT_STATUS_MAP[parsed.data.status] } : {}),
  }

  return proxyCalendarRequest("PATCH", `/calendar/shared-events/${encodeURIComponent(eventId)}`, {
    body: forwardBody,
    fallbackError: "Failed to update shared event.",
    signal: req.signal,
  })
}

export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ eventId: string }> },
) {
  const { eventId } = await params
  if (!isValidIdSegment(eventId)) {
    return NextResponse.json({ error: "Invalid event ID." }, { status: 400 })
  }

  return proxyCalendarRequest(
    "DELETE",
    `/calendar/shared-events/${encodeURIComponent(eventId)}`,
    {
      fallbackError: "Failed to cancel shared event.",
      signal: req?.signal,
    },
  )
}
