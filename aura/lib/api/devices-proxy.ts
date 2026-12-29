import { getServerSession } from "next-auth"
import { getToken } from "next-auth/jwt"
import { NextRequest, NextResponse } from "next/server"

import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"
import { shouldUseSecureAuthCookies } from "@/lib/auth/guest-identity"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"
import { getNextAuthSecret } from "@/lib/auth/secrets"

/** Lists the person's signed-in devices, or signs some of them out first. */
export async function proxyDevices(req: NextRequest, signOut?: { id?: string }) {
  const jwt = signSessionInternalJwt((await getServerSession(authOptions))?.user)
  if (!jwt) return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  // Only the raw token says which session this is.
  const token = await getToken({ req, secret: getNextAuthSecret(), secureCookie: shouldUseSecureAuthCookies(req) })
  const current = token?.sessionId ?? ""
  if (signOut && !current) {
    return NextResponse.json({ error: "Reload the page and try again." }, { status: 409 })
  }
  try {
    const res = await fetch(backendUrl(`/user/devices${signOut ? "/sign-out" : `?current=${encodeURIComponent(current)}`}`), {
      method: signOut ? "POST" : "GET",
      headers: { Authorization: `Bearer ${jwt}`, "Content-Type": "application/json" },
      body: signOut ? JSON.stringify({ current, id: signOut.id }) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })
    const answer = await res.json().catch(() => null)
    if (res.ok) return NextResponse.json({ ...answer, named: Boolean(current) })
    const detail = typeof answer?.detail === "string" ? answer.detail : "Something went wrong. Please try again."
    return NextResponse.json({ error: detail }, { status: res.status })
  } catch (err) {
    console.error("[devices] request failed:", err instanceof Error ? err.name : "error")
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}
