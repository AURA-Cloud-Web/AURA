import { NextRequest, NextResponse } from "next/server"
import {
  CALENDAR_LINK_COOKIE,
  CALENDAR_RETURN_PATHS,
  calendarLinkCookieOptions,
  calendarLinkCookieValue,
  calendarLinkSecret,
} from "@/lib/api/calendar-link"
import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

const ALLOWED_SCOPES = new Set(["events", "readonly"])

export async function GET(req: NextRequest) {
  const requested = req.nextUrl.searchParams.get("return_to") ?? "/dashboard"
  const returnTo = CALENDAR_RETURN_PATHS.has(requested) ? requested : "/dashboard"

  const scope = req.nextUrl.searchParams.get("scope")
  if (scope !== null && !ALLOWED_SCOPES.has(scope)) {
    return NextResponse.json({ error: "Invalid calendar OAuth scope." }, { status: 400 })
  }

  const params = new URLSearchParams({ return_to: returnTo })
  if (scope) {
    params.set("scope", scope)
  }
  const { verifier, challenge } = calendarLinkSecret()
  params.set("code_challenge", challenge)

  const answer = await proxyCalendarRequest("GET", `/calendar/connect?${params.toString()}`, {
    fallbackError: "Failed to start calendar connection",
    signal: req.signal,
  })
  if (!answer.ok) return answer

  const response = NextResponse.json(await answer.json())
  response.cookies.set(
    CALENDAR_LINK_COOKIE,
    calendarLinkCookieValue(verifier, returnTo),
    calendarLinkCookieOptions(req, 10 * 60),
  )
  return response
}
