import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function GET() {
  return proxyCalendarRequest("GET", "/calendar/status", {
    fallbackError: "Failed to check calendar status",
  })
}
