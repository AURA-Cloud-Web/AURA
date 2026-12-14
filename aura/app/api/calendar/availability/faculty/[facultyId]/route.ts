import { NextResponse } from "next/server"
import { z } from "zod"
import { isValidIdSegment, proxyCalendarRequest } from "@/lib/api/calendar-proxy"

const dateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "Date must be YYYY-MM-DD")

const querySchema = z.object({
  date: dateSchema.optional(),
  start_date: dateSchema.optional(),
  end_date: dateSchema.optional(),
  duration_minutes: z.coerce.number().int().min(5).max(240).optional(),
})

export async function GET(
  req: Request,
  { params }: { params: Promise<{ facultyId: string }> },
) {
  const { facultyId } = await params
  if (!isValidIdSegment(facultyId)) {
    return NextResponse.json({ error: "Invalid faculty ID." }, { status: 400 })
  }

  const { searchParams } = new URL(req.url)
  const parsed = querySchema.safeParse({
    date: searchParams.get("date") ?? undefined,
    start_date: searchParams.get("start_date") ?? undefined,
    end_date: searchParams.get("end_date") ?? undefined,
    duration_minutes: searchParams.get("duration_minutes") ?? undefined,
  })
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid availability query." },
      { status: 400 },
    )
  }

  const qs = new URLSearchParams()
  if (parsed.data.date) qs.set("date", parsed.data.date)
  if (parsed.data.start_date) qs.set("start_date", parsed.data.start_date)
  if (parsed.data.end_date) qs.set("end_date", parsed.data.end_date)
  if (parsed.data.duration_minutes !== undefined) {
    qs.set("duration_minutes", String(parsed.data.duration_minutes))
  }

  const query = qs.toString()
  return proxyCalendarRequest(
    "GET",
    `/calendar/availability/faculty/${encodeURIComponent(facultyId)}${query ? `?${query}` : ""}`,
    {
      fallbackError: "Failed to load faculty availability.",
      signal: req.signal,
    },
  )
}
