/** Switching windows back and forth is not a reason to ask the server again. */
const FRESH_MS = 10_000

/** Calls `refresh` when the person comes back to the tab, unless it was called just before. */
export function onReturn(refresh: () => void): () => void {
  let last = Date.now()
  const onFocus = () => {
    if (Date.now() - last < FRESH_MS) return
    last = Date.now()
    refresh()
  }
  window.addEventListener("focus", onFocus)
  return () => window.removeEventListener("focus", onFocus)
}
