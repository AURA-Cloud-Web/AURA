import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"
import { isAdminUser } from "@/lib/auth/admin"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"

export const LLM_PROVIDERS = ["gemini", "groq"] as const
export type LlmProvider = (typeof LLM_PROVIDERS)[number]

export function isLlmProvider(value: string): value is LlmProvider {
  return (LLM_PROVIDERS as readonly string[]).includes(value)
}

export function isValidKeyId(value: string): boolean {
  return /^[A-Za-z0-9._:-]{1,96}$/.test(value)
}

/** Whose keys a route manages: the caller's own, or the shared ones for guests. */
export type KeyScope = "user" | "platform"

const BACKEND_PATH: Record<KeyScope, string> = {
  user: "/user/llm-keys",
  platform: "/admin/llm-keys",
}

/**
 * Forwards an API-keys call to FastAPI as the signed-in user. The backend checks
 * admin rights again for the platform scope.
 *
 * The internal JWT carries `email` because the backend buckets a signed-in user's
 * daily question quota by email (see chat_routes._resolve_request). Leave it out
 * and the "questions left" figure returned here would come from a different
 * bucket than the one chat actually spends.
 *
 * Guests have no durable identity to attach a stored credential to, so they are
 * refused here without a backend round trip.
 */
export async function proxyLlmKeys(
  scope: KeyScope,
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
): Promise<Response> {
  const session = await getServerSession(authOptions)
  if (!session?.user?.erpId || !session.user.role) {
    return NextResponse.json({ error: "Sign in to manage your API keys." }, { status: 401 })
  }
  if (scope === "platform" && !isAdminUser(session.user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }

  let token: string
  try {
    token = signInternalJwt({
      // Shared keys are an admin action, also when the admin is a student.
      role: scope === "platform" ? "admin" : session.user.role,
      erpId: session.user.erpId,
      department: session.user.department,
      email: session.user.email ?? undefined,
    })
  } catch (err) {
    console.error("[llm-keys] failed to mint internal JWT:", err)
    return NextResponse.json({ error: "Internal server error" }, { status: 500 })
  }

  try {
    const res = await fetch(backendUrl(`${BACKEND_PATH[scope]}${path}`), {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })

    const payload = await res.json().catch(() => null)
    if (!res.ok) {
      // FastAPI's `detail` is written for end users (e.g. "The provider rejected
      // this key."), so it is safe to show. Never log the request body: it holds a key.
      const detail =
        payload && typeof payload.detail === "string" ? payload.detail : "Could not update your API keys."
      return NextResponse.json({ error: detail }, { status: res.status })
    }
    return NextResponse.json(payload)
  } catch (err) {
    console.error(`[llm-keys] ${method} failed:`, err instanceof Error ? err.name : "error")
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}

/** PUT replaces the primary key; POST adds one. Body: { apiKey, label?, dailyTokenLimit? } */
export async function saveLlmKey(
  scope: KeyScope,
  method: "PUT" | "POST",
  req: Request,
  provider: string,
) {
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }
  const parsed = body as { apiKey?: unknown; label?: unknown; dailyTokenLimit?: unknown } | null
  const apiKey = parsed?.apiKey
  if (typeof apiKey !== "string" || apiKey.length > 512) {
    return NextResponse.json({ error: "Enter a valid API key." }, { status: 400 })
  }

  const forward: Record<string, unknown> = { apiKey }
  if (typeof parsed?.label === "string" && parsed.label.trim().length > 0) {
    forward.label = parsed.label.trim().slice(0, 48)
  }
  if (typeof parsed?.dailyTokenLimit === "number" && Number.isFinite(parsed.dailyTokenLimit) && parsed.dailyTokenLimit >= 0) {
    forward.dailyTokenLimit = Math.floor(parsed.dailyTokenLimit)
  }

  return proxyLlmKeys(scope, method, method === "PUT" ? `/${provider}` : `/${provider}/entries`, forward)
}

export async function updateLlmKey(scope: KeyScope, req: Request, provider: string, keyId: string) {
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }
  if (!isValidKeyId(keyId)) {
    return NextResponse.json({ error: "Invalid key identifier." }, { status: 400 })
  }

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }

  const parsed = body as {
    label?: unknown
    isActive?: unknown
    isPrimary?: unknown
    dailyTokenLimit?: unknown
    clearDailyLimit?: unknown
  } | null

  const forward: Record<string, unknown> = {}
  if (typeof parsed?.label === "string") {
    forward.label = parsed.label.trim().slice(0, 48)
  }
  if (typeof parsed?.isActive === "boolean") {
    forward.isActive = parsed.isActive
  }
  if (typeof parsed?.isPrimary === "boolean") {
    forward.isPrimary = parsed.isPrimary
  }
  if (typeof parsed?.dailyTokenLimit === "number" && Number.isFinite(parsed.dailyTokenLimit) && parsed.dailyTokenLimit >= 0) {
    forward.dailyTokenLimit = Math.floor(parsed.dailyTokenLimit)
  }
  if (parsed?.clearDailyLimit === true) {
    forward.clearDailyLimit = true
  }

  return proxyLlmKeys(scope, "PATCH", `/${provider}/entries/${encodeURIComponent(keyId)}`, forward)
}

export async function removeLlmKey(scope: KeyScope, provider: string, keyId: string) {
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }
  if (!isValidKeyId(keyId)) {
    return NextResponse.json({ error: "Invalid key identifier." }, { status: 400 })
  }
  return proxyLlmKeys(scope, "DELETE", `/${provider}/entries/${encodeURIComponent(keyId)}`)
}
