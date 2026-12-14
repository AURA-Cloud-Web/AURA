import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

const searchQuerySchema = z.object({
  q: z.string().trim().max(128).optional(),
  role: z.enum(["faculty", "student", "all"]).optional(),
  limit: z.coerce.number().int().min(1).max(50).optional(),
})

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const parsed = searchQuerySchema.safeParse({
    q: searchParams.get("q") ?? undefined,
    role: searchParams.get("role") ?? undefined,
    limit: searchParams.get("limit") ?? undefined,
  })
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid directory search parameters." },
      { status: 400 },
    )
  }

  const params = new URLSearchParams()
  if (parsed.data.q) params.set("q", parsed.data.q)
  if (parsed.data.role) params.set("role", parsed.data.role)
  if (parsed.data.limit !== undefined) params.set("limit", String(parsed.data.limit))

  const query = params.toString()
  return proxyCalendarRequest("GET", `/calendar/directory/search${query ? `?${query}` : ""}`, {
    fallbackError: "Failed to search university directory.",
    signal: req.signal,
  })
}
