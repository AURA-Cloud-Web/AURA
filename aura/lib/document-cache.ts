/** Module-level cache for citation source markdown. Shared by the viewer
 *  sheet and hover prefetch so reopening / hovering the same path is free. */
const documentCache = new Map<string, string>()
const MAX_ENTRIES = 32

const inflight = new Map<string, { request: Promise<string>; controller: AbortController }>()

export function getCachedDocument(path: string): string | undefined {
  const cached = documentCache.get(path)
  if (cached !== undefined) {
    documentCache.delete(path)
    documentCache.set(path, cached)
  }
  return cached
}

export function setCachedDocument(path: string, content: string): void {
  if (path.startsWith("campus_pulse/")) return
  documentCache.delete(path)
  documentCache.set(path, content)
  if (documentCache.size > MAX_ENTRIES) {
    const oldest = documentCache.keys().next()
    if (!oldest.done) documentCache.delete(oldest.value)
  }
}

export function clearDocumentCache(): void {
  documentCache.clear()
  for (const { controller } of inflight.values()) controller.abort()
  inflight.clear()
}

/** Fetch a document into the cache without touching UI state. Dedupes
 *  concurrent requests for the same path. */
export function prefetchDocumentContent(path: string): Promise<string> {
  const cached = getCachedDocument(path)
  if (cached !== undefined) return Promise.resolve(cached)

  const existing = inflight.get(path)
  if (existing) return existing.request

  const controller = new AbortController()
  const request = fetch(`/api/documents?path=${encodeURIComponent(path)}`, { signal: controller.signal })
    .then(async (res) => {
      if (!res.ok) {
        const body = (await res.json().catch(() => null)) as { error?: string } | null
        throw new Error(body?.error ?? "Failed to load document")
      }
      return res.json() as Promise<{ content: string }>
    })
    .then((data) => {
      controller.signal.throwIfAborted()
      setCachedDocument(path, data.content)
      return data.content
    })
    .finally(() => {
      if (inflight.get(path)?.controller === controller) inflight.delete(path)
    })

  inflight.set(path, { request, controller })
  return request
}
