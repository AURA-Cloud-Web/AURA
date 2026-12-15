import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const hhmmSchema = z.string().regex(/^\d{2}:\d{2}$/, "Time must be HH:MM")
const dateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "Date must be YYYY-MM-DD")

const ruleSchema = z
  .object({
    rule_id: z.string().min(1).max(128).optional(),
    rule_type: z.enum(["recurring_office_hours", "one_time_available", "unavailable"]),
    day_of_week: z.number().int().min(0).max(6).nullish(),
    day: z.string().max(16).nullish(),
    date: dateSchema.nullish(),
    start_time: hhmmSchema,
    end_time: hhmmSchema,
    slot_duration_minutes: z.number().int().min(10).max(240).optional(),
    buffer_minutes: z.number().int().min(0).max(120).optional(),
    location: z.string().max(256).nullish(),
    meeting_link: z.string().max(1024).nullish(),
    label: z.string().max(160).nullish(),
    is_active: z.boolean().optional(),
  })
  .refine((r) => r.start_time < r.end_time, {
    message: "End time must be after start time.",
  })

const putRulesSchema = z.union([
  ruleSchema,
  z.object({ rules: z.array(ruleSchema).max(50) }),
])

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const includeInactive = searchParams.get("include_inactive")
  const query = includeInactive === "true" ? "?include_inactive=true" : ""
  return proxyCalendarRequest("GET", `/calendar/availability/rules${query}`, {
    fallbackError: "Failed to load faculty availability rules.",
    signal: req.signal,
  })
}

export async function PUT(req: Request) {
  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = putRulesSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid availability rule payload." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest("PUT", "/calendar/availability/rules", {
    body: parsed.data,
    fallbackError: "Failed to save faculty availability rules.",
    signal: req.signal,
  })
}
