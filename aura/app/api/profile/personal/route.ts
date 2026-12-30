import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"
import { readJsonBody } from "@/lib/api/calendar-proxy"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"
import { matchesExpectedAccount } from "@/lib/api/account-guard"
import { authOptions } from "@/lib/auth/options"

/** The name and interests someone gives AURA, kept on the account so all devices agree. */
async function proxy(req: Request, method: "GET" | "PUT", body?: unknown) {
  const user = (await getServerSession(authOptions))?.user
  const token = user?.role === "guest" ? null : signSessionInternalJwt(user)
  if (!token) return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  if (!matchesExpectedAccount(req, user?.email)) {
    return NextResponse.json({ error: "Account changed" }, { status: 409 })
  }
  try {
    const res = await fetch(backendUrl("/profile/personal"), {
      method,
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })
    if (!res.ok) return NextResponse.json({ error: "Your profile is unavailable right now." }, { status: res.status })
    return NextResponse.json(await res.json())
  } catch (err) {
    console.error("[profile/personal] request failed:", err instanceof Error ? err.name : "error")
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}

export async function GET(req: Request) {
  return proxy(req, "GET")
}

export async function PUT(req: Request) {
  const body = await readJsonBody(req)
  return body.ok ? proxy(req, "PUT", body.data) : body.response
}
