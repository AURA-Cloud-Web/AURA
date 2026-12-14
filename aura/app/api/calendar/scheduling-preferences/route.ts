import { NextResponse } from "next/server"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

export async function GET(): Promise<Response>
export async function GET(req: Request): Promise<Response>
export async function GET(req?: Request): Promise<Response> {
  return proxyCalendarRequest("GET", "/calendar/scheduling-preferences", {
    fallbackError: "Failed to load scheduling preferences.",
    signal: req?.signal,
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
    signal: req.signal,
  })
}

export async function DELETE(): Promise<Response>
export async function DELETE(req: Request): Promise<Response>
export async function DELETE(req?: Request): Promise<Response> {
  return proxyCalendarRequest("DELETE", "/calendar/scheduling-preferences", {
    fallbackError: "Failed to reset scheduling preferences.",
    signal: req?.signal,
  })
}
