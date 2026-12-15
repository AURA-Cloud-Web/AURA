import { NextResponse } from "next/server"
import { z } from "zod"
import { isValidIdSegment, proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

const actionSchema = z.object({
  action: z.enum(["pause", "resume", "cancel", "evaluate", "replan", "approve", "reject"]),
  revision: z.number().int().nonnegative().optional(),
  reason: z.string().max(1000).optional(),
})

export async function POST(
  req: Request,
  { params }: { params: Promise<{ goalId: string }> },
) {
  const { goalId } = await params
  if (!isValidIdSegment(goalId)) {
    return NextResponse.json({ error: "Invalid goal ID." }, { status: 400 })
  }

  const body = await readJsonBody(req)
  if (!body.ok) return body.response

  const parsed = actionSchema.safeParse(body.data)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message ?? "Invalid goal action." },
      { status: 400 },
    )
  }

  const { action, revision, reason } = parsed.data
  const forwardBody: Record<string, unknown> = {}
  if (revision !== undefined) forwardBody.revision = revision
  if (reason !== undefined) forwardBody.reason = reason

  return proxyCalendarRequest(
    "POST",
    `/calendar/goals/${encodeURIComponent(goalId)}/${action}`,
    {
      body: Object.keys(forwardBody).length > 0 ? forwardBody : undefined,
      fallbackError: `Failed to ${action} goal.`,
      signal: req.signal,
    },
  )
}
