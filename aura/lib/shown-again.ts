/** Coming back sooner than this is not worth asking the server again. */
const MIN_GAP_MS = 10_000

/**
 * Runs `load` now, and again whenever the person comes back to this tab or app. An installed
 * app stays open for days, so without this it would keep showing what it loaded first.
 * Returns the cleanup.
 */
export function loadWhenShown(load: () => void): () => void {
  let last = Date.now()
  load()
  const onChange = () => {
    if (document.visibilityState !== "visible" || Date.now() - last < MIN_GAP_MS) return
    last = Date.now()
    load()
  }
  document.addEventListener("visibilitychange", onChange)
  return () => document.removeEventListener("visibilitychange", onChange)
}
