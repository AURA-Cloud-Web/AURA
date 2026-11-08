/** Legacy unscoped records have no provable owner and are never auto-imported. */
export function chatStorageKeys(scope: string) {
  const suffix = encodeURIComponent(scope)
  return {
    threads: `aura-threads-v3:${suffix}`,
    profile: `aura-profile-v3:${suffix}`,
    active: `aura-active-thread-v3:${suffix}`,
  }
}
