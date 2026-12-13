import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function POST() {
  return proxyCalendarRequest("POST", "/calendar/scheduling-preferences/reset-learned", {
    fallbackError: "Failed to reset learned preferences.",
  })
}
