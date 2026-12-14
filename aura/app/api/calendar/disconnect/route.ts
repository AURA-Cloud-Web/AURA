import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function DELETE(): Promise<Response>
export async function DELETE(req: Request): Promise<Response>
export async function DELETE(req?: Request): Promise<Response> {
  return proxyCalendarRequest("DELETE", "/calendar/disconnect", {
    fallbackError: "Failed to disconnect calendar",
    signal: req?.signal,
  })
}
