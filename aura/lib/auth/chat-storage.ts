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
    /** Ids of chats deleted here that the account has not heard of yet. */
    unsentDeletions: `aura-unsent-deletions-v1:${suffix}`,
  }
}

export function unsentDeletions(key: string): string[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(key) ?? "[]")
    return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === "string") : []
  } catch {
    return []
  }
}

export function changeUnsentDeletions(key: string, change: { add?: string[]; remove?: string[] }): void {
  const ids = [...new Set([...unsentDeletions(key), ...(change.add ?? [])])].filter((id) => !change.remove?.includes(id))
  try {
    if (ids.length) localStorage.setItem(key, JSON.stringify(ids.slice(-500)))
    else localStorage.removeItem(key)
  } catch {
    // Storage is full or blocked. The deletion is still sent once.
  }
}
