import { NextResponse } from "next/server"
import { getServerSession, type Session } from "next-auth"
import { z } from "zod"
import { isAdminUser } from "@/lib/auth/admin"
import { authOptions } from "@/lib/auth/options"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"

function forbidden() {
  return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
}

/** Prefer FastAPI's `detail` field over the raw JSON body for client toasts. */
async function backendErrorMessage(res: Response, fallback: string): Promise<string> {
  const errText = await res.text().catch(() => "")
  if (!errText) return fallback
  try {
    const parsed = JSON.parse(errText) as { detail?: unknown; error?: unknown }
    if (typeof parsed.detail === "string" && parsed.detail.trim()) return parsed.detail
    if (typeof parsed.error === "string" && parsed.error.trim()) return parsed.error
  } catch {
    // Non-JSON backend body — return as-is.
  }
  return errText
}

const moveSchema = z.object({
  ids: z.array(z.number().int().positive()).min(1).max(100),
  status: z.enum(["open", "in_progress", "resolved"]),
})

/** Asks the server as this admin. `failed` is what the person reads when it can't. */
async function askBackend(user: Session["user"], path: string, failed: string, body?: unknown) {
  const internalToken = signInternalJwt({
    role: "admin",
    erpId: user.erpId,
    department: user.department,
    email: user.email ?? undefined,
  })
  try {
    const res = await fetch(backendUrl(path), {
      method: body ? "POST" : "GET",
      headers: { Authorization: `Bearer ${internalToken}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })
    if (!res.ok) {
      const error = res.status >= 500 ? failed : await backendErrorMessage(res, failed)
      return NextResponse.json({ error }, { status: res.status })
    }
    return NextResponse.json(await res.json())
  } catch (err) {
    console.error("[admin API] bug reports error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}

export async function GET(req: Request) {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return forbidden()
  }

  const { searchParams } = new URL(req.url)
  const qs = new URLSearchParams({
    limit: searchParams.get("limit") ?? "100",
    offset: searchParams.get("offset") ?? "0",
  })
  for (const name of ["status", "category", "q", "role", "days"]) {
    const value = searchParams.get(name)
    if (value) qs.set(name, value)
  }
  return askBackend(session.user, `/bug-report/admin/list?${qs}`, "Failed to fetch bug reports")
}

/** Moves several reports at once. */
export async function POST(req: Request) {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return forbidden()
  }
  const parsed = moveSchema.safeParse(await req.json().catch(() => null))
  if (!parsed.success) {
    return NextResponse.json({ error: "Pick up to 100 reports and where to move them" }, { status: 400 })
  }
  return askBackend(session.user, "/bug-report/admin/move", "Failed to move the reports", parsed.data)
}
