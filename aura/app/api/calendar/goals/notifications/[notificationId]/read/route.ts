import { NextResponse } from "next/server"
import { isValidIdSegment, proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function POST(
  req: Request,
  { params }: { params: Promise<{ notificationId: string }> },
) {
  const { notificationId } = await params
  if (!isValidIdSegment(notificationId)) {
    return NextResponse.json({ error: "Invalid notification ID." }, { status: 400 })
  }
  return proxyCalendarRequest(
    "POST",
    `/calendar/goals/notifications/${encodeURIComponent(notificationId)}/read`,
    {
      fallbackError: "Failed to mark notification as read.",
      signal: req?.signal,
    },
  )
}
