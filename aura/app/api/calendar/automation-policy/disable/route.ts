import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function POST(): Promise<Response>
export async function POST(req: Request): Promise<Response>
export async function POST(req?: Request): Promise<Response> {
  return proxyCalendarRequest("POST", "/calendar/automation-policy/disable", {
    fallbackError: "Failed to disable automation.",
    signal: req?.signal,
  })
}
