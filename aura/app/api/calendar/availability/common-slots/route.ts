import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const dateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "Date must be YYYY-MM-DD")

const commonSlotsSchema = z.object({
  participant_erp_ids: z.array(z.string().trim().min(1).max(64)).min(1).max(30),
  optional_erp_ids: z.array(z.string().trim().min(1).max(64)).max(30).optional(),
  date: dateSchema.optional(),
  start_date: dateSchema.optional(),
  end_date: dateSchema.optional(),
  start_at: z.string().min(10).max(64).optional(),
  end_at: z.string().min(10).max(64).optional(),
  duration_minutes: z.number().int().min(5).max(480).default(30),
  preferred_period: z.enum(["morning", "afternoon", "evening", "any"]).optional(),
  limit: z.number().int().min(1).max(20).optional(),
  include_google_calendar: z.boolean().optional(),
})

export async function POST(req: Request) {
  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = commonSlotsSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid common slots request." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest("POST", "/calendar/availability/common-slots", {
    body: parsed.data,
    fallbackError: "Failed to find common meeting slots.",
    signal: req.signal,
  })
}
