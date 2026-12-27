import { NextResponse } from "next/server"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"
import { forwardIdempotencyKey } from "@/lib/api/idempotency"

export async function GET(): Promise<Response>
export async function GET(req: Request): Promise<Response>
export async function GET(req?: Request): Promise<Response> {
  const sp = req ? new URL(req.url).searchParams : null
  const qs = new URLSearchParams()
  const status = sp?.get("status")
  const refresh = sp?.get("refresh")
  if (status) qs.set("status", status)
  if (refresh === "true") qs.set("refresh", "true")
  const query = qs.toString() ? `?${qs.toString()}` : ""
  return proxyCalendarRequest("GET", `/calendar/goals${query}`, {
    fallbackError: "Failed to load scheduling goals.",
    signal: req?.signal,
  })
}

export async function POST(req: Request) {
  const parsed = await readJsonBody(req)
  if (!parsed.ok) return parsed.response
  if (!parsed.data || typeof parsed.data !== "object" || Array.isArray(parsed.data)) {
    return NextResponse.json({ error: "Invalid goal payload." }, { status: 400 })
  }
  return proxyCalendarRequest("POST", "/calendar/goals", {
    body: parsed.data,
    fallbackError: "Failed to create scheduling goal.",
    headers: forwardIdempotencyKey(req),
    signal: req.signal,
  })
}
