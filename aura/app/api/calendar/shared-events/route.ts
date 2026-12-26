import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"
import { forwardIdempotencyKey } from "@/lib/api/idempotency"

const listQuerySchema = z.object({
  visibility: z.enum(["university", "department", "cohort", "invite_only"]).optional(),
  category: z.string().trim().max(64).optional(),
  from_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).optional(),
  to_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).optional(),
  limit: z.coerce.number().int().min(1).max(200).optional(),
  offset: z.coerce.number().int().min(0).optional(),
})

const createSharedEventSchema = z.object({
  title: z.string().trim().min(2).max(200),
  description: z.string().max(2000).optional(),
  category: z.string().trim().min(1).max(64).default("seminar"),
  event_type: z.string().trim().min(1).max(64).optional(),
  visibility: z.enum(["university", "department", "cohort", "invite_only"]).default("department"),
  visibility_scope: z.enum(["university", "department", "cohort", "invite_only"]).optional(),
  department: z.string().max(128).optional(),
  target_year: z.number().int().min(1).max(6).nullish(),
  target_sem: z.number().int().min(1).max(12).nullish(),
  target_sec: z.string().trim().min(1).max(16).nullish(),
  start_at: z.string().min(10).max(64),
  end_at: z.string().min(10).max(64),
  timezone: z.string().trim().min(1).max(64).optional(),
  location: z.string().max(256).optional(),
  meeting_link: z.string().max(1024).optional(),
  max_participants: z.number().int().min(1).max(5000).optional(),
  invitee_erp_ids: z.array(z.string().trim().min(1).max(64)).max(200).optional(),
  invited_erp_ids: z.array(z.string().trim().min(1).max(64)).max(200).optional(),
})

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const parsed = listQuerySchema.safeParse({
    visibility: searchParams.get("visibility") ?? undefined,
    category: searchParams.get("category") ?? undefined,
    from_date: searchParams.get("from_date") ?? undefined,
    to_date: searchParams.get("to_date") ?? undefined,
    limit: searchParams.get("limit") ?? undefined,
    offset: searchParams.get("offset") ?? undefined,
  })
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid shared events query." },
      { status: 400 },
    )
  }

  const qs = new URLSearchParams()
  if (parsed.data.visibility) qs.set("visibility", parsed.data.visibility)
  if (parsed.data.category) qs.set("category", parsed.data.category)
  if (parsed.data.from_date) qs.set("from_date", parsed.data.from_date)
  if (parsed.data.to_date) qs.set("to_date", parsed.data.to_date)
  if (parsed.data.limit !== undefined) qs.set("limit", String(parsed.data.limit))
  if (parsed.data.offset) qs.set("offset", String(parsed.data.offset))

  const query = qs.toString()
  return proxyCalendarRequest("GET", `/calendar/shared-events${query ? `?${query}` : ""}`, {
    fallbackError: "Failed to load shared university events.",
    signal: req.signal,
  })
}

export async function POST(req: Request) {
  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = createSharedEventSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid shared event payload." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest("POST", "/calendar/shared-events", {
    body: parsed.data,
    fallbackError: "Failed to create shared event.",
    headers: forwardIdempotencyKey(req),
    signal: req.signal,
  })
}
