/**
 * Keys for requests that create something. A retry of the same request sends
 * the same key, so the backend answers it once however often it arrives. The
 * key is dropped once an answer comes back, so asking for the same thing again
 * later creates a new record.
 */
const pending = new Map<string, string>()

const HEADER = "Idempotency-Key"

/** The unfinished key for this request, or a new one. */
export function idempotencyKey(scope: string, payload: unknown): string {
  const request = `${scope}\n${JSON.stringify(payload)}`
  const existing = pending.get(request)
  if (existing) return existing
  // crypto.randomUUID is missing on plain http, such as a phone testing a dev server.
  const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("")
  pending.set(request, key)
  return key
}

/** Call when the request succeeded. */
export function settleIdempotencyKey(key: string): void {
  for (const [request, value] of pending) {
    if (value === key) pending.delete(request)
  }
}

export function idempotencyHeader(key: string): Record<string, string> {
  return { [HEADER]: key }
}

/** Passes the browser's key on to the backend, which checks its format. */
export function forwardIdempotencyKey(req: Request): Record<string, string> {
  const key = req.headers.get(HEADER)
  return key ? { [HEADER]: key } : {}
}
