import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { authOptions } from "@/lib/auth/options"
import { backendUrl } from "@/lib/api/backend"
import {
  createBackendTimeoutSignal,
  DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
  isFetchTimeoutError,
} from "@/lib/api/calendar-proxy"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"

export async function GET(): Promise<Response>
export async function GET(request: Request): Promise<Response>
export async function GET(request?: Request): Promise<Response> {
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  const { signal, cleanup } = createBackendTimeoutSignal(
    DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
    request?.signal,
  )

  try {
    const res = await fetch(backendUrl("/profile/cohort-options"), {
      method: "GET",
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal,
    })

    if (!res.ok) {
      let errDetail = "Failed to fetch cohort options"
      try {
        const errJson = await res.json()
        if (errJson?.detail) errDetail = errJson.detail
      } catch {
        // ignore
      }
      return NextResponse.json({ error: errDetail }, { status: res.status })
    }

    return NextResponse.json(await res.json())
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[profile/cohort-options] GET timed out")
      return NextResponse.json({ error: "Cohort options request timed out" }, { status: 504 })
    }
    console.error("[profile/cohort-options] GET failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}
