import { NextResponse } from "next/server"
import { isValidIdSegment, proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

export async function GET(
  req: Request,
  { params }: { params: Promise<{ goalId: string }> },
) {
  const { goalId } = await params
  if (!isValidIdSegment(goalId)) {
    return NextResponse.json({ error: "Invalid goal ID." }, { status: 400 })
  }
  return proxyCalendarRequest("GET", `/calendar/goals/${encodeURIComponent(goalId)}`, {
    fallbackError: "Failed to load goal details.",
    signal: req?.signal,
  })
}

export async function PATCH(
  req: Request,
  { params }: { params: Promise<{ goalId: string }> },
) {
  const { goalId } = await params
  if (!isValidIdSegment(goalId)) {
    return NextResponse.json({ error: "Invalid goal ID." }, { status: 400 })
  }
  const parsed = await readJsonBody(req)
  if (!parsed.ok) return parsed.response
  if (!parsed.data || typeof parsed.data !== "object" || Array.isArray(parsed.data)) {
    return NextResponse.json({ error: "Invalid goal update payload." }, { status: 400 })
  }
  return proxyCalendarRequest("PATCH", `/calendar/goals/${encodeURIComponent(goalId)}`, {
    body: parsed.data,
    fallbackError: "Failed to update scheduling goal.",
    signal: req.signal,
  })
}
