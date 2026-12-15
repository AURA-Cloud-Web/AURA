import { NextResponse } from "next/server"
import { z } from "zod"
import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

const notifQuerySchema = z.object({
  unread_only: z.enum(["true", "false"]).optional(),
  limit: z.coerce.number().int().min(1).max(200).optional(),
  kind: z.string().trim().max(64).optional(),
})

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const parsed = notifQuerySchema.safeParse({
    unread_only: searchParams.get("unread_only") ?? undefined,
    limit: searchParams.get("limit") ?? undefined,
    kind: searchParams.get("kind") ?? undefined,
  })
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid notification query." },
      { status: 400 },
    )
  }

  const qs = new URLSearchParams()
  if (parsed.data.unread_only) qs.set("unread_only", parsed.data.unread_only)
  if (parsed.data.limit !== undefined) qs.set("limit", String(parsed.data.limit))
  if (parsed.data.kind) qs.set("kind", parsed.data.kind)

  const query = qs.toString()
  return proxyCalendarRequest("GET", `/calendar/notifications${query ? `?${query}` : ""}`, {
    fallbackError: "Failed to load calendar notifications.",
    signal: req.signal,
  })
}
