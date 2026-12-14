import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const policySchema = z.object({
  automation_level: z.number().int().min(0).max(3),
  automation_disabled: z.boolean().optional(),
})

export async function GET(): Promise<Response>
export async function GET(req: Request): Promise<Response>
export async function GET(req?: Request): Promise<Response> {
  return proxyCalendarRequest("GET", "/calendar/automation-policy", {
    fallbackError: "Failed to load automation policy.",
    signal: req?.signal,
  })
}

export async function PUT(req: Request) {
  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = policySchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid automation policy." },
      { status: 400 },
    )
  }

  return proxyCalendarRequest("PUT", "/calendar/automation-policy", {
    body: parsed.data,
    fallbackError: "Failed to update automation policy.",
    signal: req.signal,
  })
}
