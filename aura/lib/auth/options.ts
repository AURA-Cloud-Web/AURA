import { NextAuthOptions, DefaultSession } from "next-auth"
import GoogleProvider from "next-auth/providers/google"
import CredentialsProvider from "next-auth/providers/credentials"
import { backendUrl } from "@/lib/api/backend"
import { isAdminUser } from "@/lib/auth/admin"
import { shouldUseSecureAuthCookies } from "@/lib/auth/guest-identity"
import { currentDevice } from "@/lib/auth/device"
import { readTwoFactorTicket, signInternalJwt } from "@/lib/auth/internal-jwt"
import { isTwoFactorPending } from "@/lib/auth/two-factor"
import {
  getGoogleOAuthCredentials,
  getNextAuthSecret,
  requireInternalResolveSecret,
} from "@/lib/auth/secrets"

type Role = "student" | "faculty" | "admin" | "guest"

declare module "next-auth" {
  interface Session {
    user: {
      role: Role
      /** Admin access on top of `role`, e.g. a student who is also an admin. */
      isAdmin?: boolean
      erpId: string
      department?: string
      // Timetable-cohort fields, populated from user_identity_map at login.
      // Display/lookup only — never used for authorization decisions.
      fullName?: string
      currentYear?: number
      currentSem?: number
      currentSec?: string
      currentLabGroup?: string
      facultyInitials?: string
      /** Signed in with Google, but the authenticator code is still owed. Has no identity yet. */
      twoFactorPending?: boolean
      /** When this browser last went through Google, in seconds. */
      signedInAt?: number
    } & DefaultSession["user"]
  }

  interface User {
    role?: Role
    isAdmin?: boolean
    erpId?: string
    department?: string
    fullName?: string
    currentYear?: number
    currentSem?: number
    currentSec?: string
    currentLabGroup?: string
    facultyInitials?: string
    twoFactor?: string
  }
}

declare module "next-auth/jwt" {
  interface JWT {
    role?: Role
    isAdmin?: boolean
    erpId?: string
    department?: string
    fullName?: string
    currentYear?: number
    currentSem?: number
    currentSec?: string
    currentLabGroup?: string
    facultyInitials?: string
    /** The enrolment this account signs in with; unset when it has no second step. */
    twoFactor?: string
    /** The enrolment this session gave a code for. */
    twoFactorPassed?: string
    /** Names this sign-in in the list of devices (Settings > Security). Unset in older cookies. */
    sessionId?: string
    signedInAt?: number
  }
}

interface ErpIdentity {
  role: Role
  isAdmin: boolean
  erpId: string
  department: string
  fullName?: string
  currentYear?: number
  currentSem?: number
  currentSec?: string
  currentLabGroup?: string
  facultyInitials?: string
  twoFactor?: string
}

/** Raw /internal/resolve-identity body: snake_case from the API, camelCase tolerated. */
interface ResolveIdentityBody {
  role?: Role
  is_admin?: boolean
  erp_id?: string
  erpId?: string
  department?: string
  dept?: string
  full_name?: string
  fullName?: string
  current_year?: number
  currentYear?: number
  current_sem?: number
  currentSem?: number
  current_sec?: string
  currentSec?: string
  current_lab_group?: string
  currentLabGroup?: string
  faculty_initials?: string
  facultyInitials?: string
  two_factor?: string | null
}

/**
 * Fetches the user's ERP Identity from the backend Auth DB. This is where
 * student_profile fields (name/role/current_year/current_sem/current_sec)
 * enter AURA — pulled from user_identity_map via /internal/resolve-identity
 * at login, then carried in the session + signed internal JWT. It is also
 * re-pulled periodically for a signed-in user (see refreshedIdentity below),
 * because otherwise those claims are frozen for the 30-day session.
 */
function toErpIdentity(raw: unknown): ErpIdentity {
  const data = (raw ?? {}) as ResolveIdentityBody
  const erpId = data.erp_id || data.erpId
  if (
    !["student", "faculty", "admin", "guest"].includes(data.role ?? "") ||
    typeof erpId !== "string" || !erpId.trim()
  ) {
    throw new Error("Invalid identity response")
  }
  return {
    role: data.role as Role,
    isAdmin: data.is_admin === true,
    erpId,
    department: data.department || data.dept || "",
    fullName: data.full_name || data.fullName || undefined,
    currentYear: data.current_year ?? data.currentYear ?? undefined,
    currentSem: data.current_sem ?? data.currentSem ?? undefined,
    currentSec: data.current_sec ?? data.currentSec ?? undefined,
    currentLabGroup: data.current_lab_group ?? data.currentLabGroup ?? undefined,
    facultyInitials: data.faculty_initials ?? data.facultyInitials ?? undefined,
    twoFactor: data.two_factor ?? undefined,
  }
}

/**
 * "gone" is deliberately distinct from "error": the backend answers 404 only
 * when there is definitively no active account for the email. Everything else
 * that can go wrong (network, timeout, 5xx, a misconfigured secret or IP
 * allowlist) is "error" and must never be treated as a revocation.
 */
type ResolveResult =
  | { kind: "ok"; identity: ErpIdentity }
  | { kind: "gone" }
  | { kind: "error" }

function isTimeoutOrAbortError(error: unknown): boolean {
  if (error instanceof DOMException || error instanceof Error) {
    return error.name === "TimeoutError" || error.name === "AbortError"
  }
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    ((error as { name?: unknown }).name === "TimeoutError" ||
      (error as { name?: unknown }).name === "AbortError")
  )
}

async function resolveErpIdentity(
  email: string,
  opts: { refresh?: boolean; timeoutMs?: number; sessionId?: string } = {},
): Promise<ResolveResult> {
  try {
    // refresh=true asks the backend for a READ-ONLY lookup. The default call is
    // the login-time resolve, which write-through-persists academic scope
    // (bumping version counters) and creates rows -- fine once per login, not
    // once a minute per online user.
    // It also says which sign-in is asking, so one that was signed out ends here.
    let query = `email=${encodeURIComponent(email)}`
    if (opts.refresh) {
      const device = await currentDevice()
      query += `&refresh=true&session=${encodeURIComponent(opts.sessionId ?? "")}`
      if (device) query += `&device=${encodeURIComponent(device)}`
    }
    const res = await fetch(backendUrl(`/internal/resolve-identity?${query}`), {
      headers: {
        "Content-Type": "application/json",
        "X-Internal-Secret": requireInternalResolveSecret(),
      },
      ...(opts.timeoutMs ? { signal: AbortSignal.timeout(opts.timeoutMs) } : {}),
    })

    if (res.status === 404) return { kind: "gone" }
    if (!res.ok) {
      console.error("[NextAuth] Failed to lookup ERP identity:", res.status, await res.text().catch(() => ""))
      return { kind: "error" }
    }

    return { kind: "ok", identity: toErpIdentity(await res.json()) }
  } catch (error) {
    if (isTimeoutOrAbortError(error)) {
      console.warn(
        `[NextAuth] Identity lookup timed out after ${opts.timeoutMs ?? "default"}ms; falling back to existing session claims.`,
      )
    } else {
      console.error("[NextAuth] Error calling lookup endpoint:", error)
    }
    return { kind: "error" }
  }
}

async function lookupErpIdentity(email: string): Promise<ErpIdentity | null> {
  const result = await resolveErpIdentity(email, { timeoutMs: IDENTITY_SIGNIN_TIMEOUT_MS })
  if (result.kind === "gone") {
    console.error("[NextAuth] Failed to lookup ERP identity: 404")
  }
  return result.kind === "ok" ? result.identity : null
}

// ── Re-validating a signed-in user's identity ────────────────────────────────
//
// role / erpId / cohort used to be copied into the NextAuth token once, at
// sign-in, and trusted for the whole 30-day session. Both layers then act on
// that frozen claim: the Next.js admin routes check session.user.role, and the
// internal JWT minted for the backend carries it. Backend admin operations
// already require live bindings, but frontend session claims also need to
// reflect "revoke dashboard access" -- which demotes
// user_identity_map.role and revokes the bindings -- did not take effect for a
// signed-in admin until their cookie expired, up to 30 days later.
//
// NextAuth runs the jwt() callback on every session read, so it is the one
// place to fix that for the whole app. A short in-process cache keeps it from
// being a backend call per request.

const DEMO_EMAILS = new Set([
  "demo.student@dau.ac.in",
  "demo.faculty@dau.ac.in",
  "demo.admin@dau.ac.in",
])

const IDENTITY_REFRESH_DEFAULT_MS = 60_000
const IDENTITY_ERROR_RETRY_MS = 15_000
const IDENTITY_REFRESH_TIMEOUT_MS = 8_000
const IDENTITY_SIGNIN_TIMEOUT_MS = 10_000
const IDENTITY_CACHE_MAX = 5_000

/** IDENTITY_REFRESH_SECONDS: unset = 60s; 0 = disabled (the old behaviour). */
function identityRefreshMs(): number {
  const raw = process.env.IDENTITY_REFRESH_SECONDS
  if (raw === undefined || raw === "") return IDENTITY_REFRESH_DEFAULT_MS
  const seconds = Number(raw)
  return Number.isFinite(seconds) && seconds >= 0 ? seconds * 1000 : IDENTITY_REFRESH_DEFAULT_MS
}

interface IdentityCacheEntry {
  at: number
  ttlMs: number
  promise: Promise<ResolveResult>
  lastOk?: Extract<ResolveResult, { kind: "ok" }>
  refreshing?: Promise<ResolveResult>
}

const identityCache = new Map<string, IdentityCacheEntry>()

/**
 * Cached, de-duplicated refresh lookup with stale-while-revalidate when valid
 * claims are already cached. First lookups (cache miss) and transient-error
 * retries await the backend; subsequent refreshes after the fresh interval
 * return the last known good claims immediately while refreshing in the
 * background so SSR navigation never blocks on backend latency.
 */
function refreshedIdentity(email: string, intervalMs: number, sessionId = ""): Promise<ResolveResult> {
  const key = `${email.trim().toLowerCase()}|${sessionId}`
  const now = Date.now()
  const hit = identityCache.get(key)
  if (hit && now - hit.at < hit.ttlMs) return hit.promise

  if (hit && hit.lastOk) {
    const staleOk = hit.lastOk
    hit.at = now
    hit.ttlMs = intervalMs
    hit.promise = Promise.resolve(staleOk)
    if (!hit.refreshing) {
      hit.refreshing = resolveErpIdentity(email, {
        refresh: true,
        timeoutMs: IDENTITY_REFRESH_TIMEOUT_MS,
        sessionId,
      })
        .then((result) => {
          if (result.kind === "ok") {
            hit.lastOk = result
            hit.at = Date.now()
            hit.ttlMs = intervalMs
            hit.promise = Promise.resolve(result)
          } else if (result.kind === "gone") {
            identityCache.delete(key)
          } else {
            hit.at = Date.now()
            hit.ttlMs = IDENTITY_ERROR_RETRY_MS
          }
          return result
        })
        .finally(() => {
          hit.refreshing = undefined
        })
    }
    return hit.promise
  }

  if (identityCache.size >= IDENTITY_CACHE_MAX) {
    for (const [k, v] of identityCache) {
      if (now - v.at >= v.ttlMs) identityCache.delete(k)
    }
    if (identityCache.size >= IDENTITY_CACHE_MAX) identityCache.clear()
  }

  const entry: IdentityCacheEntry = {
    at: now,
    ttlMs: intervalMs, // while in flight, so concurrent callers share the promise
    promise: Promise.resolve<ResolveResult>({ kind: "error" }),
  }
  entry.promise = resolveErpIdentity(email, {
    refresh: true,
    timeoutMs: IDENTITY_REFRESH_TIMEOUT_MS,
    sessionId,
  }).then((result) => {
    if (result.kind === "ok") {
      entry.lastOk = result
      entry.ttlMs = intervalMs
    } else if (result.kind === "error") {
      entry.ttlMs = IDENTITY_ERROR_RETRY_MS
    } else {
      identityCache.delete(key)
      entry.ttlMs = 0
    }
    return result
  })
  identityCache.set(key, entry)
  return entry.promise
}

export const authOptions: NextAuthOptions = {
  // A getter, not a plain array: NextAuth (and every getServerSession(authOptions)
  // call across the app) reads `.providers` fresh on each access instead of once
  // at module import. Previously `googleCreds` was resolved to a top-level const
  // and baked into a static providers array at cold-start/import time — on a
  // serverless or edge deployment that import can happen before secrets are
  // injected, or the module can simply stay warm for a long time, so a
  // credential fix/rotation wouldn't take effect until the process restarted.
  get providers() {
    const googleCreds = getGoogleOAuthCredentials()
    if (!googleCreds && process.env.NODE_ENV === "production") {
      console.warn(
        "[auth] GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET unset — Google Workspace sign-in disabled; guest chat still works.",
      )
    }
    return [
      ...(googleCreds
        ? [
          GoogleProvider({
            checks: ["pkce", "state"],
            clientId: googleCreds.clientId,
            clientSecret: googleCreds.clientSecret,
            authorization: {
              params: {
                prompt: "select_account",
              },
            },
          }),
        ]
        : []),
      // SEC-02 fix: previously gated only on `NODE_ENV === "development"`
      // with hardcoded passwords (Student@123, Faculty@123, Admin@123)
      // baked into the source. If NODE_ENV were ever left unset/misconfigured
      // in staging (a common operator mistake), those hardcoded passwords
      // would grant real login — including admin — in a deployed instance.
      // Now: (1) demo accounts require an explicit opt-in flag, (2) that
      // flag is hard-blocked in production no matter what, and (3) the
      // passwords themselves must come from the environment — there is no
      // in-source fallback to leak.
      ...(process.env.ENABLE_DEMO_ACCOUNTS === "true" && process.env.NODE_ENV !== "production"
        ? [
          CredentialsProvider({
            name: "Demo Account",
            credentials: {
              email: { label: "Email", type: "text" },
              password: { label: "Password", type: "password" },
            },
            async authorize(credentials) {
              const studentPw = process.env.DEMO_STUDENT_PASSWORD
              const facultyPw = process.env.DEMO_FACULTY_PASSWORD
              const adminPw = process.env.DEMO_ADMIN_PASSWORD

              if (
                studentPw &&
                credentials?.email === "demo.student@dau.ac.in" &&
                credentials?.password === studentPw
              ) {
                return { id: "demo-stud", email: credentials.email, name: "Demo Student" }
              }
              if (
                facultyPw &&
                credentials?.email === "demo.faculty@dau.ac.in" &&
                credentials?.password === facultyPw
              ) {
                return { id: "demo-fac", email: credentials.email, name: "Demo Faculty" }
              }
              if (
                adminPw &&
                credentials?.email === "demo.admin@dau.ac.in" &&
                credentials?.password === adminPw
              ) {
                return { id: "demo-admin", email: credentials.email, name: "Demo Admin" }
              }
              return null
            },
          }),
        ]
        : []),
    ]
  },
  session: {
    strategy: "jwt",
    // 30-day persistent login. The sliding updateAge means the JWT is only
    // re-signed when it's older than 24 h — reducing unnecessary re-fetches
    // while keeping the 30-day window alive for active users.
    maxAge: 30 * 24 * 60 * 60, // 30 days
    updateAge: 24 * 60 * 60, // refresh JWT at most once per day
  },
  // Use Secure cookies only over HTTPS so local `next start` / Playwright HTTP builds work.
  useSecureCookies: shouldUseSecureAuthCookies(),
  cookies: {
    sessionToken: {
      name: shouldUseSecureAuthCookies()
        ? "__Secure-next-auth.session-token"
        : "next-auth.session-token",
      options: {
        httpOnly: true,
        sameSite: "lax",
        path: "/",
        secure: shouldUseSecureAuthCookies(),
        // Explicit maxAge makes this a persistent cookie (not a session cookie).
        // Without this the browser discards it on close even if maxAge is set
        // in the NextAuth session config above.
        maxAge: 30 * 24 * 60 * 60, // 30 days in seconds
      },
    },
  },
  callbacks: {
    async signIn({ user, account }) {
      if (account?.provider === "google") {
        const email = user.email || ""
        // Only official @dau.ac.in accounts may sign in. Anyone else
        // (including personal Gmail addresses) should use the anonymous
        // guest chat instead — see the "Continue as Guest" option on
        // /login and the anonymous cookie flow in app/api/chat/route.ts.
        if (!email.endsWith("@dau.ac.in")) {
          return "/login?error=DomainNotAllowed"
        }

        try {
          const res = await fetch(backendUrl(`/internal/resolve-identity?email=${encodeURIComponent(email)}`), {
            headers: {
              "Content-Type": "application/json",
              "X-Internal-Secret": requireInternalResolveSecret(),
            },
            signal: AbortSignal.timeout(IDENTITY_SIGNIN_TIMEOUT_MS),
          })

          if (res.status === 409) return "/login?error=IdentityConflict"
          if (res.status === 404) {
            return "/login?error=NotRegistered"
          }
          if (!res.ok) {
            return "/login?error=ServerError"
          }

          const data = await res.json()
          if (data.role === "guest" && data.programme_unmapped) {
            return "/login?error=ProgrammeUnmapped"
          }
          user.role = data.role
          user.isAdmin = data.is_admin === true
          user.erpId = data.erp_id || data.erpId
          user.department = data.department || data.dept || ""
          user.fullName = data.full_name || data.fullName || undefined
          user.currentYear = data.current_year ?? data.currentYear ?? undefined
          user.currentSem = data.current_sem ?? data.currentSem ?? undefined
          user.currentSec = data.current_sec ?? data.currentSec ?? undefined
          user.currentLabGroup = data.current_lab_group ?? data.currentLabGroup ?? undefined
          user.facultyInitials = data.faculty_initials ?? data.facultyInitials ?? undefined
          user.twoFactor = data.two_factor ?? undefined
          return true
        } catch (err) {
          if (isTimeoutOrAbortError(err)) {
            console.warn(`[NextAuth] SignIn identity lookup timed out after ${IDENTITY_SIGNIN_TIMEOUT_MS}ms.`)
          } else {
            console.error("[NextAuth] SignIn callback lookup failed:", err)
          }
          return "/login?error=ServerError"
        }
      }
      return true
    },
    async jwt({ token, user, trigger, session }) {
      // If it's the first sign-in (user object is available), lookup the ERP identity
      const demoAccountsEnabled =
        process.env.ENABLE_DEMO_ACCOUNTS === "true" && process.env.NODE_ENV !== "production"
      if (user && user.email) {
        if (demoAccountsEnabled && user.email === "demo.student@dau.ac.in") {
          token.role = "student"
          token.erpId = "DEMO123"
          token.department = "ICT"
          token.fullName = "Demo Student"
          token.currentYear = 3
          token.currentSem = 5
          token.currentSec = "A"
        } else if (demoAccountsEnabled && user.email === "demo.faculty@dau.ac.in") {
          token.role = "faculty"
          token.erpId = "FAC123"
          token.department = "ICT"
          token.fullName = "Demo Faculty"
        } else if (demoAccountsEnabled && user.email === "demo.admin@dau.ac.in") {
          token.role = "admin"
          token.erpId = "ADM123"
          token.department = "IT"
          token.fullName = "Demo Admin"
        } else if (user.erpId) {
          token.role = user.role
          token.isAdmin = user.isAdmin
          token.erpId = user.erpId
          token.department = user.department
          token.fullName = user.fullName
          token.currentYear = user.currentYear
          token.currentSem = user.currentSem
          token.currentSec = user.currentSec
          token.currentLabGroup = user.currentLabGroup
          token.facultyInitials = user.facultyInitials
          token.twoFactor = user.twoFactor
        } else {
          const erpData = await lookupErpIdentity(user.email)
          if (erpData) {
            token.role = erpData.role
            token.isAdmin = erpData.isAdmin
            token.erpId = erpData.erpId
            token.department = erpData.department
            token.fullName = erpData.fullName
            token.currentYear = erpData.currentYear
            token.currentSem = erpData.currentSem
            token.currentSec = erpData.currentSec
            token.currentLabGroup = erpData.currentLabGroup
            token.facultyInitials = erpData.facultyInitials
            token.twoFactor = erpData.twoFactor
          }
        }
        token.sessionId = crypto.randomUUID()
        token.signedInAt = Math.floor(Date.now() / 1000)
      } else if (!user) {
        // A later read of an existing session (not a sign-in): re-validate the
        // identity so a revocation / role change / cohort change reaches a
        // signed-in user in about a minute rather than at cookie expiry.
        // Guests (no email, or role "guest") and demo accounts have no row to
        // re-validate and are left alone.
        const intervalMs = identityRefreshMs()
        const email = token.email
        if (
          intervalMs > 0 &&
          email &&
          token.erpId &&
          token.role &&
          token.role !== "guest" &&
          !(demoAccountsEnabled && DEMO_EMAILS.has(email))
        ) {
          const result = await refreshedIdentity(email, intervalMs, token.sessionId)
          if (result.kind === "gone") {
            // Throwing from jwt() is how NextAuth v4 ends a session: its
            // session route catches it, clears the cookie and returns an empty
            // body, which getServerSession turns into null -- so every API
            // handler answers 401 and useSession() signs the client out.
            throw new Error("Session ended: this account is no longer active.")
          }
          if (result.kind === "ok") {
            const fresh = result.identity
            token.role = fresh.role
            token.isAdmin = fresh.isAdmin
            token.erpId = fresh.erpId
            token.department = fresh.department
            token.fullName = fresh.fullName
            token.currentYear = fresh.currentYear
            token.currentSem = fresh.currentSem
            token.currentSec = fresh.currentSec
            token.currentLabGroup = fresh.currentLabGroup
            token.facultyInitials = fresh.facultyInitials
            token.twoFactor = fresh.twoFactor
          }
          // "error": the backend couldn't answer. Keep the existing claims --
          // an outage must not sign everyone out.
        }
        // The browser hands over what the server signed after accepting a code
        // (lib/api/two-factor-proxy.ts); nothing else it sends here is trusted.
        if (trigger === "update" && email) {
          const passed = readTwoFactorTicket(session?.twoFactorTicket, email)
          if (passed) token.twoFactorPassed = passed
          // Settings > Security, for a cookie from before sessions had a name.
          if (session?.nameSession === true) token.sessionId ??= crypto.randomUUID()
        }
      }

      return token
    },
    async session({ session, token }) {
      if (session.user && isTwoFactorPending(token)) {
        // No ERP ID and no role, so every route and page treats this as nobody.
        session.user = {
          email: session.user.email,
          name: session.user.name,
          role: "guest",
          erpId: "",
          twoFactorPending: true,
        }
      } else if (session.user) {
        session.user.role = token.role as Role
        session.user.isAdmin = isAdminUser(token)
        session.user.erpId = token.erpId as string
        session.user.department = token.department as string | undefined
        session.user.fullName = token.fullName as string | undefined
        session.user.currentYear = token.currentYear as number | undefined
        session.user.currentSem = token.currentSem as number | undefined
        session.user.currentSec = token.currentSec as string | undefined
        session.user.currentLabGroup = token.currentLabGroup as string | undefined
        session.user.facultyInitials = token.facultyInitials as string | undefined
        session.user.signedInAt = token.signedInAt
      }
      return session
    },
  },
  events: {
    // Signing out also ends the session on the server, so a copy of the cookie is worth nothing.
    async signOut({ token }) {
      if (!token?.sessionId || !token.erpId || !token.role) return
      try {
        await fetch(backendUrl("/user/devices/sign-out"), {
          method: "POST",
          headers: {
            Authorization: `Bearer ${signInternalJwt({ role: token.role, erpId: token.erpId })}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ current: token.sessionId, id: token.sessionId }),
          signal: AbortSignal.timeout(3_000),
        })
      } catch {
        // The browser forgets the cookie either way.
      }
    },
  },
  secret: getNextAuthSecret(),
  pages: {
    signIn: "/login",
    error: "/login",
  },
}
