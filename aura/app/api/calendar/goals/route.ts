import { NextResponse } from "next/server"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const status = searchParams.get("status")
  const query = status ? `?${new URLSearchParams({ status })}` : ""
  return proxyCalendarRequest("GET", `/calendar/goals${query}`, {
    fallbackError: "Failed to load scheduling goals.",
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
  })
}
