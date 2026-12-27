/** A page that keeps failing says so a few times, not thousands. */
const MAX_PER_PAGE_LOAD = 5

// Caused by the browser, an extension or a lost connection rather than by AURA's code.
const NOT_OURS = /^(ResizeObserver loop|Script error\.?$|Failed to fetch$|Load failed$|NetworkError when)/
const EXTENSION = /(chrome|moz|safari-web)-extension:\/\//

/**
 * Reports errors nothing in the page handled. Error boundaries hand theirs over with
 * `window.reportError`, which raises the same event.
 */
export function watchForErrors(): void {
  const seen = new Set<string>()

  const report = (error: unknown) => {
    const known = error instanceof Error
    const message = known ? error.message : typeof error === "string" ? error : "Unknown error"
    const stack = known ? (error.stack ?? "") : ""
    if ((known && error.name === "AbortError") || NOT_OURS.test(message) || EXTENSION.test(stack)) return
    // A server error reached the page without its message. The server has reported it already.
    if (known && "digest" in error) return
    const key = `${known ? error.name : ""}:${message}`
    if (seen.has(key) || seen.size >= MAX_PER_PAGE_LOAD) return
    seen.add(key)
    void fetch("/api/client-errors", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      keepalive: true,
      body: JSON.stringify({
        kind: known ? error.name : "Error",
        message: message.slice(0, 500),
        page: window.location.pathname,
        stack: stack.slice(0, 3000),
      }),
    }).catch(() => {})
  }

  window.addEventListener("error", (event) => report(event.error ?? event.message))
  window.addEventListener("unhandledrejection", (event) => report(event.reason))
}
