import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { backendUrl } from "@/lib/api/backend"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"

/**
 * Shared BFF proxy for authenticated Phase 3 calendar endpoints.
 * Rejects unauthenticated callers and guests, mints a short-lived internal JWT
 * from the server session (never trusting client identity fields), and never
 * caches responses.
 */
export async function proxyCalendarRequest(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  backendPath: string,
  options?: { body?: unknown; fallbackError?: string },
): Promise<Response> {
  const session = await getServerSession(authOptions)
  const user = session?.user
  if (!user?.erpId || !user.role || user.role === "guest") {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let token: string
  try {
    token = signInternalJwt({
      role: user.role,
      erpId: user.erpId,
      department: user.department,
      email: user.email ?? undefined,
      fullName: user.fullName,
      currentYear: user.currentYear,
      currentSem: user.currentSem,
      currentSec: user.currentSec,
      currentLabGroup: user.currentLabGroup,
      facultyInitials: user.facultyInitials,
    })
  } catch (err) {
    console.error("[calendar-proxy] failed to mint internal JWT:", err)
    return NextResponse.json({ error: "Internal server error" }, { status: 500 })
  }

  try {
    const res = await fetch(backendUrl(backendPath), {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(options?.body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
    })

    const payload = await res.json().catch(() => null)
    if (!res.ok) {
      if (res.status >= 500) {
        return NextResponse.json(
          { error: options?.fallbackError ?? "Calendar service failed." },
          { status: res.status },
        )
      }
      const detail =
        (payload && typeof payload.detail === "string" && payload.detail) ||
        (payload && typeof payload.error === "string" && payload.error) ||
        options?.fallbackError ||
        "Request failed."
      return NextResponse.json({ error: detail }, { status: res.status })
    }

    return NextResponse.json(payload ?? { ok: true }, { status: res.status })
  } catch (err) {
    console.error(`[calendar-proxy] ${method} ${backendPath} failed:`, err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}

export async function readJsonBody(req: Request): Promise<{ ok: true; data: unknown } | { ok: false; response: Response }> {
  try {
    return { ok: true, data: await req.json() }
  } catch {
    return { ok: false, response: NextResponse.json({ error: "Invalid JSON" }, { status: 400 }) }
  }
}

export function isValidIdSegment(value: string): boolean {
  return /^[a-zA-Z0-9_-]{1,128}$/.test(value)
}
