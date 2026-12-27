import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { backendUrl } from "@/lib/api/backend"
import { isAdminUser } from "@/lib/auth/admin"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"

/** Forwards an admin call to the backend, which checks admin rights again. */
export async function proxyAdmin(method: "GET" | "POST" | "PUT", path: string, body?: unknown) {
  const user = (await getServerSession(authOptions))?.user
  if (!user || !isAdminUser(user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }
  try {
    const res = await fetch(backendUrl(`/admin${path}`), {
      method,
      headers: {
        Authorization: `Bearer ${signInternalJwt({
          role: "admin",
          erpId: user.erpId,
          department: user.department,
          email: user.email ?? undefined,
        })}`,
        "Content-Type": "application/json",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    })
    const answer = await res.json().catch(() => null)
    if (res.ok) return NextResponse.json(answer)
    const detail = typeof answer?.detail === "string" ? answer.detail : "The backend could not do that."
    return NextResponse.json({ error: detail }, { status: res.status })
  } catch (err) {
    console.error(`[admin API] ${method} ${path} failed:`, err instanceof Error ? err.name : "error")
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}
