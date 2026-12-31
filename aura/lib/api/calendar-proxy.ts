import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { backendUrl } from "@/lib/api/backend"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"

export const DEFAULT_CALENDAR_PROXY_TIMEOUT_MS = 15_000

export function isFetchTimeoutError(err: unknown): boolean {
  if (err instanceof DOMException || err instanceof Error) {
    return err.name === "TimeoutError" || err.name === "AbortError"
  }
  return (
    typeof err === "object" &&
    err !== null &&
    "name" in err &&
    ((err as { name?: unknown }).name === "TimeoutError" ||
      (err as { name?: unknown }).name === "AbortError")
  )
}

/**
 * Combines a hard timeout with an optional client AbortSignal without calling
 * AbortSignal.any() (which throws on cross-realm jsdom AbortSignals in tests).
 */
export function createBackendTimeoutSignal(
  timeoutMs: number,
  clientSignal?: AbortSignal,
): { signal: AbortSignal; cleanup: () => void } {
  const controller = new AbortController()
  const timer = setTimeout(() => {
    controller.abort(new DOMException("Backend request timed out", "TimeoutError"))
  }, timeoutMs)

  const onClientAbort = () => {
    controller.abort(clientSignal?.reason ?? new DOMException("Request aborted", "AbortError"))
  }

  if (clientSignal) {
    if (clientSignal.aborted) {
      onClientAbort()
    } else {
      clientSignal.addEventListener("abort", onClientAbort, { once: true })
    }
  }

  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer)
      clientSignal?.removeEventListener("abort", onClientAbort)
    },
  }
}

/**
 * Shared BFF proxy for authenticated Phase 3 calendar endpoints.
 * Rejects unauthenticated callers and guests, mints a short-lived internal JWT
 * from the server session (never trusting client identity fields), enforces a
 * bounded request timeout, and never caches responses.
 */
export async function proxyCalendarRequest(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  backendPath: string,
  options?: {
    body?: unknown
    fallbackError?: string
    signal?: AbortSignal
    timeoutMs?: number
    headers?: Record<string, string>
  },
): Promise<Response> {
  const session = await getServerSession(authOptions)
  const user = session?.user
  if (!user?.erpId || !user.role || user.role === "guest") {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let token: string | null
  try {
    token = signSessionInternalJwt(user)
    if (!token) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
    }
  } catch (err) {
    console.error("[calendar-proxy] failed to mint internal JWT:", err)
    return NextResponse.json({ error: "Internal server error" }, { status: 500 })
  }

  const timeoutMs = options?.timeoutMs ?? DEFAULT_CALENDAR_PROXY_TIMEOUT_MS
  const { signal, cleanup } = createBackendTimeoutSignal(timeoutMs, options?.signal)

  try {
    const res = await fetch(backendUrl(backendPath), {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(options?.body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...options?.headers,
      },
      body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
      signal,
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
    if (isFetchTimeoutError(err)) {
      console.warn(`[calendar-proxy] ${method} ${backendPath} timed out or aborted after ${timeoutMs}ms`)
      return NextResponse.json(
        { error: options?.fallbackError ?? "Request timed out." },
        { status: 504 },
      )
    }
    console.error(`[calendar-proxy] ${method} ${backendPath} failed:`, err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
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

/** Ids of people. A professor's comes from the email address, so it may have dots: FAC_ABHIJIT.M */
export function isValidErpId(value: string): boolean {
  return /^[A-Za-z0-9_.-]{1,64}$/.test(value) && value !== "." && !value.includes("..")
}
