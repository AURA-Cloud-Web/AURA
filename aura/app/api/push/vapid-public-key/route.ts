import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { authOptions } from "@/lib/auth/options"
import { backendUrl } from "@/lib/api/backend"
import {
  createBackendTimeoutSignal,
  DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
  isFetchTimeoutError,
} from "@/lib/api/calendar-proxy"

export async function GET(): Promise<Response>
export async function GET(request: Request): Promise<Response>
export async function GET(request?: Request): Promise<Response> {
  const session = await getServerSession(authOptions)
  if (!session?.user?.erpId) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  const { signal, cleanup } = createBackendTimeoutSignal(
    DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
    request?.signal,
  )

  try {
    const res = await fetch(backendUrl("/push/vapid-public-key"), {
      cache: "no-store",
      signal,
    })
    if (!res.ok) {
      return NextResponse.json({ error: "Push notifications are not configured yet" }, { status: res.status })
    }
    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[push/vapid-public-key] GET timed out")
      return NextResponse.json({ error: "Push key request timed out" }, { status: 504 })
    }
    console.error("[push/vapid-public-key] GET failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}
