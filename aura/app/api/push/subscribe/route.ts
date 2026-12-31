import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"
import { z } from "zod"

import { authOptions } from "@/lib/auth/options"
import { backendUrl } from "@/lib/api/backend"
import {
  createBackendTimeoutSignal,
  DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
  isFetchTimeoutError,
} from "@/lib/api/calendar-proxy"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"

const ALLOWED_PUSH_HOSTS = [
  "fcm.googleapis.com",
  "android.googleapis.com",
  "updates.push.services.mozilla.com",
  "push.services.mozilla.com",
  "web.push.apple.com",
  "push.apple.com",
  "notify.windows.com",
]

function isAllowedPushEndpoint(raw: string): boolean {
  try {
    const parsed = new URL(raw.trim())
    if (parsed.protocol !== "https:") return false
    if (parsed.username || parsed.password) return false
    if (parsed.port && parsed.port !== "443") return false
    const host = parsed.hostname.toLowerCase()
    if (!host) return false
    return ALLOWED_PUSH_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`))
  } catch {
    return false
  }
}

// Shape of a standard browser PushSubscription (subscription.toJSON()) plus the
// UA string the client attaches. Validated so we never forward unbounded input.
const subscribeSchema = z.object({
  endpoint: z
    .string()
    .trim()
    .min(1)
    .max(2048)
    .url()
    .refine(isAllowedPushEndpoint, { message: "Unsupported Web Push endpoint" }),
  keys: z.object({
    p256dh: z.string().min(1).max(256),
    auth: z.string().min(1).max(256),
  }),
  user_agent: z.string().max(1024).optional(),
})

export async function POST(req: Request) {
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let rawBody: unknown
  try {
    rawBody = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }

  const parsed = subscribeSchema.safeParse(rawBody)
  if (!parsed.success) {
    return NextResponse.json({ error: "Invalid subscription payload" }, { status: 400 })
  }
  const body = parsed.data

  const { signal, cleanup } = createBackendTimeoutSignal(
    DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
    req.signal,
  )

  try {
    const res = await fetch(backendUrl("/push/subscribe"), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(body),
      signal,
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to subscribe" }, { status: res.status })
      }
      const errText = await res.text().catch(() => "")
      return NextResponse.json({ error: errText || "Failed to subscribe" }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[push/subscribe] POST timed out")
      return NextResponse.json({ error: "Subscription request timed out" }, { status: 504 })
    }
    console.error("[push/subscribe] POST failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}

/** Whether this browser's notifications belong to the person signed in. */
export async function GET(req: Request) {
  return aboutEndpoint(req, "GET")
}

export async function DELETE(req: Request) {
  return aboutEndpoint(req, "DELETE")
}

async function aboutEndpoint(req: Request, method: "GET" | "DELETE") {
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  const { searchParams } = new URL(req.url)
  const endpoint = searchParams.get("endpoint")
  if (!endpoint) {
    return NextResponse.json({ error: "endpoint query param is required" }, { status: 400 })
  }
  if (endpoint.length > 2048) {
    return NextResponse.json({ error: "Invalid endpoint" }, { status: 400 })
  }

  const { signal, cleanup } = createBackendTimeoutSignal(
    DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
    req.signal,
  )

  try {
    const res = await fetch(backendUrl(`/push/subscribe?endpoint=${encodeURIComponent(endpoint)}`), {
      method,
      headers: { Authorization: `Bearer ${token}` },
      signal,
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Request failed" }, { status: res.status })
      }
      const errText = await res.text().catch(() => "")
      return NextResponse.json({ error: errText || "Request failed" }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn(`[push/subscribe] ${method} timed out`)
      return NextResponse.json({ error: "Request timed out" }, { status: 504 })
    }
    console.error(`[push/subscribe] ${method} failed:`, err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}
