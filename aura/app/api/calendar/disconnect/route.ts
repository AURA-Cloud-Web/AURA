import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function DELETE() {
  return proxyCalendarRequest("DELETE", "/calendar/disconnect", {
    fallbackError: "Failed to disconnect calendar",
  })
}
