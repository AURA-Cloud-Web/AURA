import { NextResponse } from "next/server"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

export async function GET() {
  return proxyCalendarRequest("GET", "/calendar/scheduling-preferences", {
    fallbackError: "Failed to load scheduling preferences.",
  })
}

export async function PUT(req: Request) {
  const parsed = await readJsonBody(req)
  if (!parsed.ok) return parsed.response
  if (!parsed.data || typeof parsed.data !== "object" || Array.isArray(parsed.data)) {
    return NextResponse.json({ error: "Invalid preference payload." }, { status: 400 })
  }
  return proxyCalendarRequest("PUT", "/calendar/scheduling-preferences", {
    body: parsed.data,
    fallbackError: "Failed to save scheduling preferences.",
  })
}

export async function DELETE() {
  return proxyCalendarRequest("DELETE", "/calendar/scheduling-preferences", {
    fallbackError: "Failed to reset scheduling preferences.",
  })
}
