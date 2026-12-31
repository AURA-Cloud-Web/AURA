import { randomUUID, createHmac, timingSafeEqual } from "crypto"
import { isIPv6 } from "net"

/**
 * SEC-07 fix: previously, `aura-guest-id` alone (a random UUID, httpOnly)
 * was used directly as the `erpId` claim in the internal JWT — i.e. as the
 * quota-bucket key for the 10/day guest limit. httpOnly stops JS-based
 * theft, but the review's threat model is broader: "any user who can
 * observe one guest's aura-guest-id cookie value can include it in their
 * own request to share that guest's quota bucket" (e.g. via a log line, a
 * proxy/debugging tool, or a shared/compromised machine).
 *
 * The fix binds the effective guest id to TWO independent per-browser
 * cookie values (`aura-guest-id` + `aura-guest-secret`) via HMAC, using
 * INTERNAL_JWT_SECRET as the key. An attacker who observes only one of the
 * two values (e.g. a log line that happens to record one cookie but not
 * the other) can no longer reproduce the resulting quota-bucket key.
 *
 * The second value is this server's signature of the first, so a pair that
 * this server did not issue is replaced with a new one.
 */

const GUEST_ID_COOKIE = "aura-guest-id"
const GUEST_SECRET_COOKIE = "aura-guest-secret"
const GUEST_COOKIE_MAX_AGE = 60 * 60 * 24 * 365 // 1 year

function isProductionRuntime(): boolean {
  return process.env.NODE_ENV === "production" && !process.env.NEXT_PHASE
}

function getBindingSecret(): string {
  const secret = process.env.INTERNAL_JWT_SECRET
  if (secret) return secret
  if (isProductionRuntime()) {
    throw new Error("FATAL: INTERNAL_JWT_SECRET is not set. Set it before starting the server.")
  }
  return "test-internal-secret-for-auth-middleware"
}

function signGuestId(guestId: string): string {
  return createHmac("sha256", getBindingSecret()).update(`guest-cookie:${guestId}`).digest("hex")
}

function isIssued(guestId?: string, guestSecret?: string): boolean {
  if (!guestId || !guestSecret || guestId.length > 64) return false
  const expected = Buffer.from(signGuestId(guestId))
  const actual = Buffer.from(guestSecret)
  return actual.length === expected.length && timingSafeEqual(actual, expected)
}

function deriveErpId(guestId: string, guestSecret: string): string {
  const digest = createHmac("sha256", getBindingSecret())
    .update(`${guestId}:${guestSecret}`)
    .digest("hex")
    .slice(0, 32)
  return `GUEST-${digest}`
}

export interface GuestCookieValues {
  guestId: string
  guestSecret: string
  isNew: boolean
}

/** Reads the guest cookie pair, or issues a new one when this server did not issue it. */
export function readOrMintGuestCookies(cookieStore: {
  get(name: string): { value: string } | undefined
}): GuestCookieValues {
  const existingId = cookieStore.get(GUEST_ID_COOKIE)?.value
  const existingSecret = cookieStore.get(GUEST_SECRET_COOKIE)?.value

  if (existingId && existingSecret && isIssued(existingId, existingSecret)) {
    return { guestId: existingId, guestSecret: existingSecret, isNew: false }
  }
  const guestId = `GUEST-${randomUUID()}`
  return { guestId, guestSecret: signGuestId(guestId), isNew: true }
}

/** The first 64 bits of an IPv6 address, which is what one connection usually gets. */
function network(address: string): string {
  if (!isIPv6(address) || address.includes(".")) return address
  const [head, tail = ""] = address.toLowerCase().split("::")
  const left = head ? head.split(":") : []
  const right = tail ? tail.split(":") : []
  const groups = address.includes("::")
    ? [...left, ...Array(8 - left.length - right.length).fill("0"), ...right]
    : left
  return groups.slice(0, 4).map((group) => group.replace(/^0+(?=.)/, "")).join(":")
}

/**
 * The network a guest writes from, as a keyed hash that does not reveal the
 * address. The backend uses it so that one network cannot use up the questions
 * all guests share. Vercel sets the header itself and drops a visitor's own.
 * Undefined anywhere else, because the header could be made up there.
 */
export function guestSource(headers: { get(name: string): string | null }): string | undefined {
  if (!process.env.VERCEL) return undefined
  const address = headers.get("x-real-ip")?.trim()
  if (!address) return undefined
  return createHmac("sha256", getBindingSecret()).update(`guest-source:${network(address)}`).digest("hex").slice(0, 32)
}

/** The value to actually use as `erpId` for quota keying / the internal JWT. */
export function guestErpId(values: GuestCookieValues): string {
  return deriveErpId(values.guestId, values.guestSecret)
}

/** Cookie options shared by both guest cookies and NextAuth config. */
export function shouldUseSecureAuthCookies(req?: {
  nextUrl?: { protocol?: string }
  headers?: { get(name: string): string | null }
}): boolean {
  const nextAuthUrl = process.env.NEXTAUTH_URL?.trim()
  if (nextAuthUrl) return nextAuthUrl.startsWith("https://")
  if (req) {
    const proto = req.headers
      ?.get("x-forwarded-proto")
      ?.split(",")[0]
      ?.trim()
      .toLowerCase()
    if (proto === "https") return true
    if (proto === "http") return false
    if (req.nextUrl?.protocol === "https:") return true
    if (req.nextUrl?.protocol === "http:") return false
  }
  return process.env.NODE_ENV === "production"
}

export function guestCookieOptions(req?: {
  nextUrl?: { protocol?: string }
  headers?: { get(name: string): string | null }
}) {
  return {
    httpOnly: true as const,
    sameSite: "lax" as const,
    secure: shouldUseSecureAuthCookies(req),
    path: "/",
    maxAge: GUEST_COOKIE_MAX_AGE,
  }
}

export { GUEST_ID_COOKIE, GUEST_SECRET_COOKIE }
