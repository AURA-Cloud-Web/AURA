import { NextResponse } from "next/server"
import { isValidIdSegment, proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ ruleId: string }> },
) {
  const { ruleId } = await params
  if (!isValidIdSegment(ruleId)) {
    return NextResponse.json({ error: "Invalid rule ID." }, { status: 400 })
  }

  return proxyCalendarRequest(
    "DELETE",
    `/calendar/availability/rules/${encodeURIComponent(ruleId)}`,
    {
      fallbackError: "Failed to delete availability rule.",
      signal: req?.signal,
    },
  )
}
