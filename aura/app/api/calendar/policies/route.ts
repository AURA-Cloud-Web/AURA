import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const hhmmSchema = z.string().regex(/^\d{2}:\d{2}$/, "Time must be HH:MM")

const policyUpdateSchema = z.object({
  min_notice_minutes: z.number().int().min(0).max(10_080).optional(),
  max_horizon_days: z.number().int().min(1).max(180).optional(),
  min_duration_minutes: z.number().int().min(5).max(240).optional(),
  max_duration_minutes: z.number().int().min(5).max(480).optional(),
  default_duration_minutes: z.number().int().min(5).max(240).optional(),
  buffer_minutes: z.number().int().min(0).max(120).optional(),
  cancellation_deadline_minutes: z.number().int().min(0).max(10_080).optional(),
  auto_confirm_office_hours: z.boolean().optional(),
  working_hours_start: hhmmSchema.optional(),
  working_hours_end: hhmmSchema.optional(),
  allowed_booking_types: z.array(z.string().max(64)).max(10).optional(),
  department: z.string().max(128).nullish(),
})

export async function GET() {
  return proxyCalendarRequest("GET", "/calendar/policies", {
    fallbackError: "Failed to load booking policy.",
  })
}

export async function PUT(req: Request) {
  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = policyUpdateSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid booking policy payload." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest("PUT", "/calendar/policies", {
    body: parsed.data,
    fallbackError: "Failed to save booking policy.",
  })
}
