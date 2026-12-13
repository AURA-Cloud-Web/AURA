import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function POST() {
  return proxyCalendarRequest("POST", "/calendar/automation-policy/disable", {
    fallbackError: "Failed to disable automation.",
  })
}
