import type { JWT } from "next-auth/jwt"

/**
 * True while a signed-in account still owes its authenticator code. Compared by
 * enrolment, so turning two-factor login on, or setting it up again, also asks
 * the sessions that were already open.
 */
export function isTwoFactorPending(token: JWT | null | undefined): boolean {
  return Boolean(token?.twoFactor) && token?.twoFactor !== token?.twoFactorPassed
}
