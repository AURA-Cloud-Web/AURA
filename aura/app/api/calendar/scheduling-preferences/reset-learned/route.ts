import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

export async function POST(): Promise<Response>
export async function POST(req: Request): Promise<Response>
export async function POST(req?: Request): Promise<Response> {
  return proxyCalendarRequest("POST", "/calendar/scheduling-preferences/reset-learned", {
    fallbackError: "Failed to reset learned preferences.",
    signal: req?.signal,
  })
}
