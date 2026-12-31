import jwt from "jsonwebtoken"

function isProductionRuntime(): boolean {
  return process.env.NODE_ENV === "production" && !process.env.NEXT_PHASE
}

function getJwtSecret(): string {
  const secret = process.env.INTERNAL_JWT_SECRET
  if (secret) return secret
  if (isProductionRuntime()) {
    throw new Error(
      "FATAL: INTERNAL_JWT_SECRET is not set. Set it before starting the server.",
    )
  }
  return "test-internal-secret-for-auth-middleware"
}

/** Must match server/api/auth.py INTERNAL_JWT_ISSUER / AUDIENCE. */
export const INTERNAL_JWT_ISSUER = "aura-next"
export const INTERNAL_JWT_AUDIENCE = "aura-api"

export interface InternalJwtPayload {
  role: "student" | "faculty" | "admin" | "guest"
  erpId: string
  department?: string
  email?: string
  /** When this browser last went through Google, in seconds. Setting up two-factor login asks for a recent one. */
  signedInAt?: number
  // Timetable-cohort fields — display/lookup only, read by the FastAPI
  // backend's Identity dataclass (see server/api/auth.py) purely to resolve
  // which timetable cohort belongs to this student. Never used for authz.
  fullName?: string
  currentYear?: number
  currentSem?: number
  currentSec?: string
  currentLabGroup?: string
  // Faculty counterpart of the cohort fields above — read by the FastAPI
  // backend's Identity dataclass purely to resolve which timetable_master
  // rows belong to this faculty member. Never used for authz.
  facultyInitials?: string
  /** Guests only: a keyed hash of their network, see guestSource(). */
  guestSource?: string
  [key: string]: unknown
}

export interface SessionIdentityUser {
  role: InternalJwtPayload["role"]
  erpId?: string | null
  department?: string | null
  email?: string | null
  fullName?: string | null
  currentYear?: number | null
  currentSem?: number | null
  currentSec?: string | null
  currentLabGroup?: string | null
  facultyInitials?: string | null
  signedInAt?: number | null
}

/**
 * Signs an internal JWT from an authenticated NextAuth session user,
 * forwarding all 10 verified identity claims consistently across BFF routes.
 */
export function signSessionInternalJwt(user: SessionIdentityUser | null | undefined): string | null {
  if (!user?.erpId || !user.role) return null
  return signInternalJwt({
    role: user.role,
    erpId: user.erpId,
    department: user.department ?? undefined,
    email: user.email ?? undefined,
    fullName: user.fullName ?? undefined,
    currentYear: user.currentYear ?? undefined,
    currentSem: user.currentSem ?? undefined,
    currentSec: user.currentSec ?? undefined,
    currentLabGroup: user.currentLabGroup ?? undefined,
    facultyInitials: user.facultyInitials ?? undefined,
    signedInAt: user.signedInAt ?? undefined,
  })
}

/**
 * Signs a short-lived internal JWT for communicating with the Python backend.
 * Expiry is 15m. iss/aud bind the token to the Next→API hop so calendar OAuth
 * state JWTs (different aud) cannot be confused with session tokens.
 */
export function signInternalJwt(payload: InternalJwtPayload): string {
  return jwt.sign(
    {
      role: payload.role,
      erpId: payload.erpId,
      department: payload.department,
      email: payload.email,
      signedInAt: payload.signedInAt,
      fullName: payload.fullName,
      currentYear: payload.currentYear,
      currentSem: payload.currentSem,
      currentSec: payload.currentSec,
      currentLabGroup: payload.currentLabGroup,
      facultyInitials: payload.facultyInitials,
      guestSource: payload.guestSource,
    },
    getJwtSecret(),
    {
      algorithm: "HS256",
      expiresIn: "15m",
      issuer: INTERNAL_JWT_ISSUER,
      audience: INTERNAL_JWT_AUDIENCE,
    },
  )
}

/**
 * Verifies an internal JWT (iss/aud/exp/alg).
 */
export function verifyInternalJwt(token: string): InternalJwtPayload {
  return jwt.verify(token, getJwtSecret(), {
    algorithms: ["HS256"],
    issuer: INTERNAL_JWT_ISSUER,
    audience: INTERNAL_JWT_AUDIENCE,
  }) as InternalJwtPayload
}

const TWO_FACTOR_AUDIENCE = "aura-two-factor"

/**
 * Proof that the backend just accepted this account's code, carried by the
 * browser to the NextAuth jwt() callback, which can't be reached any other way.
 * Its own audience keeps it from passing as an identity, and the reverse.
 */
export function signTwoFactorTicket(email: string, enrolment: string): string {
  return jwt.sign({ enrolment }, getJwtSecret(), {
    algorithm: "HS256",
    expiresIn: "1m",
    issuer: INTERNAL_JWT_ISSUER,
    audience: TWO_FACTOR_AUDIENCE,
    subject: email.toLowerCase(),
  })
}

/** The enrolment a ticket vouches for, or null if it isn't a live ticket for this account. */
export function readTwoFactorTicket(ticket: unknown, email: string): string | null {
  if (typeof ticket !== "string") return null
  try {
    const claims = jwt.verify(ticket, getJwtSecret(), {
      algorithms: ["HS256"],
      issuer: INTERNAL_JWT_ISSUER,
      audience: TWO_FACTOR_AUDIENCE,
      subject: email.toLowerCase(),
    })
    return typeof claims === "object" && typeof claims.enrolment === "string" ? claims.enrolment : null
  } catch {
    return null
  }
}
