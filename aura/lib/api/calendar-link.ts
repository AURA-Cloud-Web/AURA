import { createHash, randomBytes } from "node:crypto"

import { shouldUseSecureAuthCookies } from "@/lib/auth/guest-identity"

/** Holds the PKCE secret of a calendar link, so only the browser that started it can finish it. */
export const CALENDAR_LINK_COOKIE = "aura-calendar-link"

export function calendarLinkSecret() {
  const verifier = randomBytes(32).toString("base64url")
  return { verifier, challenge: createHash("sha256").update(verifier).digest("base64url") }
}

export function calendarLinkCookieOptions(
  req: Parameters<typeof shouldUseSecureAuthCookies>[0],
  maxAge: number,
) {
  return {
    httpOnly: true as const,
    // "lax" still sends it when Google leads the browser back here.
    sameSite: "lax" as const,
    secure: shouldUseSecureAuthCookies(req),
    path: "/api/calendar",
    maxAge,
  }
}

export const CALENDAR_RETURN_PATHS = new Set(["/", "/dashboard", "/settings/calendar"])

export function calendarLinkCookieValue(verifier: string, returnTo: string) {
  return `${verifier}:${returnTo}`
}

export function readCalendarLinkCookie(value?: string) {
  const [verifier, returnTo] = (value ?? "").split(":")
  return {
    verifier: verifier || null,
    returnTo: CALENDAR_RETURN_PATHS.has(returnTo) ? returnTo : "/dashboard",
  }
}
