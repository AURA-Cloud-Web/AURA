import { NextResponse } from "next/server"
import type { NextRequest } from "next/server"
import { getToken } from "next-auth/jwt"

import { shouldUseSecureAuthCookies } from "@/lib/auth/guest-identity"
import { getNextAuthSecret } from "@/lib/auth/secrets"
import { isTwoFactorPending } from "@/lib/auth/two-factor"

/** Paths that never need an auth check at all (assets, NextAuth internals, etc.) */
const ALWAYS_PUBLIC_PATHS = ["/api/auth", "/_next", "/favicon.ico", "/offline", "/privacy", "/terms"]
// Anonymous guest chat (#206): /api/chat mints its own guest JWT + cookie
// quota key. Must stay reachable without a NextAuth session, otherwise the
// proxy 401s guests before the BFF can call the backend LLM.
const PUBLIC_API_PATHS = ["/api/chat", "/api/documents", "/api/memory", "/api/client-errors"]
const PUBLIC_FILE =
  /\.(?:svg|png|jpg|jpeg|gif|webp|ico|json|webmanifest|js|css|map|txt|woff2?)$/i

/** Exact match or a path-segment boundary — never a bare string prefix. */
const matchesPath = (pathname: string, base: string) =>
  pathname === base || pathname.startsWith(`${base}/`)

/**
 * True for a request that changes something and was sent by a page of another site.
 * Such a page can't send the sign-in cookie (it is SameSite=Lax); this is the second
 * lock, and it also covers the routes that guests use without one.
 * Browsers set these headers themselves, so a page can't fake them.
 */
function isFromAnotherSite(req: NextRequest): boolean {
  if (["GET", "HEAD", "OPTIONS"].includes(req.method)) return false
  const site = req.headers.get("sec-fetch-site")
  if (site) return site !== "same-origin" && site !== "none"
  // Older browsers send only Origin. A script or a health check sends neither.
  const origin = req.headers.get("origin")
  if (!origin) return false
  const host = req.headers.get("x-forwarded-host") ?? req.headers.get("host") ?? req.nextUrl.host
  return !URL.canParse(origin) || new URL(origin).host !== host
}

export async function proxy(req: NextRequest) {
  const { pathname } = req.nextUrl

  // The "looks like a static file" shortcut must not apply to API routes: it is
  // a suffix test on the whole path, and an [id]-style segment happily matches
  // "5.json", so `/api/admin/bindings/5.json` would otherwise skip this gate.
  // (Every handler also authenticates for itself; this keeps the gate honest.)
  const isApi = matchesPath(pathname, "/api")

  if (isApi && isFromAnotherSite(req)) {
    return NextResponse.json({ error: "Requests from other sites are not allowed" }, { status: 403 })
  }

  // Static assets and NextAuth internals — never need a session check.
  if (
    (!isApi && PUBLIC_FILE.test(pathname)) ||
    ALWAYS_PUBLIC_PATHS.some((p) => matchesPath(pathname, p)) ||
    PUBLIC_API_PATHS.some((p) => matchesPath(pathname, p))
  ) {
    return NextResponse.next()
  }

  let secret: string
  try {
    secret = getNextAuthSecret()
  } catch (err) {
    console.error("[proxy] auth secret misconfigured:", err)
    return NextResponse.json(
      { error: "Authentication is temporarily unavailable", code: "INTERNAL" },
      { status: 500 },
    )
  }

  const token = await getToken({
    req,
    secret,
    secureCookie: shouldUseSecureAuthCookies(req),
  })

  // Signed in with Google but still owing the second step → only the page that asks for it.
  // The session callback is what withholds the identity; this just leads the way.
  if (isTwoFactorPending(token)) {
    if (isApi) return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
    if (pathname === "/two-factor") return NextResponse.next()
    return NextResponse.redirect(new URL("/two-factor", req.url))
  }

  // Already signed in → skip the login page and go straight to the app.
  if (token && token.role !== "guest" && pathname === "/login") {
    return NextResponse.redirect(new URL("/", req.url))
  }

  // Not signed in → gate all non-login pages.
  if (!token) {
    if (pathname === "/login") {
      // Let unauthenticated users see the login page.
      return NextResponse.next()
    }
    if (pathname.startsWith("/api/")) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
    }
    return NextResponse.redirect(new URL("/login", req.url))
  }

  return NextResponse.next()
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
}
