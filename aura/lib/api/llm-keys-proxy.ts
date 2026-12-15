import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { backendUrl } from "@/lib/api/backend"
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

/**
 * Forwards a Settings > API keys call to FastAPI as the signed-in user.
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
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
): Promise<Response> {
  const session = await getServerSession(authOptions)
  if (!session?.user?.erpId || !session.user.role) {
    return NextResponse.json({ error: "Sign in to manage your API keys." }, { status: 401 })
  }

  let token: string
  try {
    token = signInternalJwt({
      role: session.user.role,
      erpId: session.user.erpId,
      department: session.user.department,
      email: session.user.email ?? undefined,
    })
  } catch (err) {
    console.error("[llm-keys] failed to mint internal JWT:", err)
    return NextResponse.json({ error: "Internal server error" }, { status: 500 })
  }

  try {
    const res = await fetch(backendUrl(path), {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      cache: "no-store",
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
