import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const hhmmSchema = z.string().regex(/^\d{2}:\d{2}$/, "Time must be HH:MM")
const daySchema = z.enum(["mon", "tue", "wed", "thu", "fri", "sat", "sun"])

const policyUpdateSchema = z.object({
  scope: z.enum(["university", "department", "faculty"]).optional(),
  scope_type: z.enum(["university", "department", "faculty"]).optional(),
  scope_id: z.string().trim().min(1).max(64).optional(),
  working_days: z.array(daySchema).min(1).max(7).optional(),
  working_hours_start: hhmmSchema.optional(),
  work_start_hhmm: hhmmSchema.optional(),
  working_hours_end: hhmmSchema.optional(),
  work_end_hhmm: hhmmSchema.optional(),
  timezone: z.string().trim().min(1).max(64).optional(),
  min_duration_minutes: z.number().int().min(5).max(480).optional(),
  max_duration_minutes: z.number().int().min(15).max(480).optional(),
  default_duration_minutes: z.number().int().min(15).max(480).optional(),
  slot_step_minutes: z.number().int().min(5).max(120).optional(),
  min_notice_minutes: z.number().int().min(0).max(43_200).optional(),
  max_horizon_days: z.number().int().min(1).max(365).optional(),
  buffer_minutes: z.number().int().min(0).max(120).optional(),
  cancellation_deadline_minutes: z.number().int().min(0).max(43_200).optional(),
  cancellation_cutoff_minutes: z.number().int().min(0).max(43_200).optional(),
  require_faculty_approval: z.boolean().optional(),
  auto_confirm_office_hours: z.boolean().optional(),
  allowed_booking_types: z.array(z.string().max(64)).max(10).optional(),
  allowed_departments: z.array(z.string().trim().min(1).max(64)).max(50).optional(),
  department: z.string().max(128).nullish(),
})

export async function GET(): Promise<Response>
export async function GET(req: Request): Promise<Response>
export async function GET(req?: Request): Promise<Response> {
  return proxyCalendarRequest("GET", "/calendar/policies", {
    fallbackError: "Failed to load booking policy.",
    signal: req?.signal,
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
    signal: req.signal,
  })
}
