import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function GET(): Promise<Response>
export async function GET(req: Request): Promise<Response>
export async function GET(req?: Request): Promise<Response> {
  return proxyCalendarRequest("GET", "/calendar/status", {
    fallbackError: "Failed to check calendar status",
    signal: req?.signal,
  })
}
