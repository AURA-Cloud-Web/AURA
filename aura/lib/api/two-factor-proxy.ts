import { getServerSession } from "next-auth"
import { getToken } from "next-auth/jwt"
import { NextRequest, NextResponse } from "next/server"
import { z } from "zod"

import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"
import { shouldUseSecureAuthCookies } from "@/lib/auth/guest-identity"
import { signInternalJwt, signSessionInternalJwt, signTwoFactorTicket } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"
import { getNextAuthSecret } from "@/lib/auth/secrets"

const codeSchema = z.object({ code: z.string().trim().min(6).max(32) })

async function forward(jwt: string, method: "GET" | "POST", path: string, body?: unknown) {
  try {
    const res = await fetch(backendUrl(`/user/two-factor${path}`), {
      method,
      headers: { Authorization: `Bearer ${jwt}`, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })
    const payload = await res.json().catch(() => null)
    if (res.ok) return { ok: true as const, payload }
    const detail = typeof payload?.detail === "string" ? payload.detail : "Something went wrong. Please try again."
    return { ok: false as const, response: NextResponse.json({ error: detail }, { status: res.status }) }
  } catch (err) {
    console.error(`[two-factor] ${method} ${path} failed:`, err instanceof Error ? err.name : "error")
    return { ok: false as const, response: NextResponse.json({ error: "Backend unavailable" }, { status: 502 }) }
  }
}

const unauthorized = () => NextResponse.json({ error: "Unauthorized" }, { status: 401 })

async function readCode(req: Request) {
  const parsed = codeSchema.safeParse(await req.json().catch(() => null))
  return parsed.success ? parsed.data : null
}

const badCode = () => NextResponse.json({ error: "Enter the 6-digit code from your app." }, { status: 400 })

/** Settings: how this account is set up. */
export async function readTwoFactor() {
  const jwt = signSessionInternalJwt((await getServerSession(authOptions))?.user)
  if (!jwt) return unauthorized()
  const result = await forward(jwt, "GET", "")
  return result.ok ? NextResponse.json(result.payload) : result.response
}

/** Settings: start, finish or turn off. Finishing answers a ticket, so this session isn't asked straight away. */
export async function changeTwoFactor(req: Request, action: "setup" | "enable" | "disable") {
  const user = (await getServerSession(authOptions))?.user
  const jwt = signSessionInternalJwt(user)
  if (!jwt || !user?.email) return unauthorized()
  const body = action === "setup" ? undefined : await readCode(req)
  if (body === null) return badCode()

  const result = await forward(jwt, "POST", `/${action}`, body)
  if (!result.ok) return result.response
  if (action !== "enable") return NextResponse.json(result.payload)
  const { enrolment, recovery_codes } = result.payload as { enrolment: string; recovery_codes: string[] }
  return NextResponse.json({ recovery_codes, ticket: signTwoFactorTicket(user.email, enrolment) })
}

/**
 * The second step of signing in. getServerSession() withholds the identity of
 * someone who hasn't done it yet, so this one route reads the raw token.
 */
export async function verifyTwoFactor(req: NextRequest) {
  const token = await getToken({
    req,
    secret: getNextAuthSecret(),
    secureCookie: shouldUseSecureAuthCookies(req),
  })
  if (!token?.erpId || !token.role || token.role === "guest" || !token.email) return unauthorized()
  const body = await readCode(req)
  if (!body) return badCode()

  const jwt = signInternalJwt({ role: token.role, erpId: token.erpId, email: token.email })
  const result = await forward(jwt, "POST", "/verify", body)
  if (!result.ok) return result.response
  const { enrolment } = result.payload as { enrolment: string }
  return NextResponse.json({ ticket: signTwoFactorTicket(token.email, enrolment) })
}
