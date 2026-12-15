import { NextResponse } from "next/server"
import { isValidIdSegment, proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function GET(
  req: Request,
  { params }: { params: Promise<{ bookingId: string }> },
) {
  const { bookingId } = await params
  if (!isValidIdSegment(bookingId)) {
    return NextResponse.json({ error: "Invalid booking ID." }, { status: 400 })
  }

  return proxyCalendarRequest(
    "GET",
    `/calendar/bookings/${encodeURIComponent(bookingId)}/audit`,
    {
      fallbackError: "Failed to load booking audit history.",
      signal: req?.signal,
    },
  )
}
