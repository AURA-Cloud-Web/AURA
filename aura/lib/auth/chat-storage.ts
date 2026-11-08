interface StorageScopeUser {
  erpId?: string | null
  role?: string | null
  email?: string | null
}

export function chatStorageScope(user?: StorageScopeUser | null): string {
  if (user?.erpId) return `${user.role === "guest" ? "guest" : "account"}:${user.erpId}`
  if (user?.email) return `account:${user.email.toLowerCase()}`
  return "anonymous"
}

/** Legacy unscoped records have no provable owner and are never auto-imported. */
export function chatStorageKeys(scope: string) {
  const suffix = encodeURIComponent(scope)
  return {
    threads: `aura-threads-v3:${suffix}`,
    profile: `aura-profile-v3:${suffix}`,
    active: `aura-active-thread-v3:${suffix}`,
  }
}
