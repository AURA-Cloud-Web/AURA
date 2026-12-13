import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

const dateQuerySchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "date query param must be YYYY-MM-DD")

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const rawDate = searchParams.get("date")
  if (!rawDate) {
    return NextResponse.json({ error: "date query param is required (YYYY-MM-DD)" }, { status: 400 })
  }

  const parsed = dateQuerySchema.safeParse(rawDate)
  if (!parsed.success) {
    return NextResponse.json({ error: parsed.error.issues[0]?.message ?? "Invalid date" }, { status: 400 })
  }

  const query = new URLSearchParams({ date: parsed.data }).toString()
  return proxyCalendarRequest("GET", `/calendar/meetings?${query}`, {
    fallbackError: "Failed to fetch calendar meetings",
  })
}
