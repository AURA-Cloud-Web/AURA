import { NextRequest, NextResponse } from "next/server"
import {
  CALENDAR_LINK_COOKIE,
  calendarLinkCookieOptions,
  readCalendarLinkCookie,
} from "@/lib/api/calendar-link"
import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

/** The backend exchanges the code with Google and reads the calendar's time zone. */
const LINK_TIMEOUT_MS = 25_000

export const maxDuration = 30

/**
 * Last step of linking a Google Calendar. The backend sends the browser here because only
 * the site knows who is signed in and holds the secret of the browser that started the link.
 */
export async function GET(req: NextRequest) {
  const { verifier, returnTo } = readCalendarLinkCookie(req.cookies.get(CALENDAR_LINK_COOKIE)?.value)
  const code = req.nextUrl.searchParams.get("code")
  const state = req.nextUrl.searchParams.get("state")

  let linked = false
  if (verifier && code && state) {
    const answer = await proxyCalendarRequest("POST", "/calendar/link", {
      body: { code, state, code_verifier: verifier },
      fallbackError: "Failed to connect the calendar",
      signal: req.signal,
      timeoutMs: LINK_TIMEOUT_MS,
    })
    linked = answer.ok
  }

  const target = new URL(returnTo, req.nextUrl.origin)
  target.searchParams.set("calendar", linked ? "connected" : "failed")
  const response = NextResponse.redirect(target)
  response.headers.set("Cache-Control", "no-store")
  response.headers.set("Referrer-Policy", "no-referrer")
  response.cookies.set(CALENDAR_LINK_COOKIE, "", calendarLinkCookieOptions(req, 0))
  return response
}
