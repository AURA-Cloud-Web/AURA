/**
 * Admin access is separate from the broad role, so one person can be a student
 * and an admin: `role` stays "student" and `isAdmin` comes from live bindings.
 * The backend checks those bindings again on every admin call.
 */
export function isAdminUser(
  user: { role?: string | null; isAdmin?: boolean | null } | null | undefined,
): boolean {
  return user?.role === "admin" || user?.isAdmin === true
}
