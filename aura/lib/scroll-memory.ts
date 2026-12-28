/** Where people were in each chat and page, for as long as the tab is open. */
const places = new Map<string, number>()

/** The address the browser's Back or Forward button last went to. */
let steppedTo: string | null = null
if (typeof window !== "undefined") {
  window.addEventListener("popstate", () => {
    steppedTo = window.location.pathname
  })
}

export function savePlace(key: string, top: number): void {
  places.set(key, top)
}

export function forgetPlace(key: string): void {
  places.delete(key)
}

export function savedPlace(key: string): number | undefined {
  return places.get(key)
}

/** True once after Back or Forward opened the current page. A click on a link starts at the top. */
export function cameByHistory(): boolean {
  const came = steppedTo !== null && steppedTo === window.location.pathname
  steppedTo = null
  return came
}

/** How long a page may take to grow back to its full height. */
const GROW_MS = 5000

/**
 * Scrolls `el` to `top`. A page that is still loading can be too short for that,
 * so keep trying as it grows, until it fits, time runs out, or the person scrolls.
 */
export function returnToPlace(el: HTMLElement, top: number): () => void {
  el.scrollTop = top
  const content = el.firstElementChild
  if (el.scrollTop >= top - 1 || !content || typeof ResizeObserver === "undefined") return () => {}

  const events = ["wheel", "touchstart", "pointerdown", "keydown"] as const
  const stop = () => {
    observer.disconnect()
    clearTimeout(timer)
    for (const name of events) window.removeEventListener(name, stop)
  }
  const observer = new ResizeObserver(() => {
    el.scrollTop = top
    if (el.scrollTop >= top - 1) stop()
  })
  const timer = setTimeout(stop, GROW_MS)
  for (const name of events) window.addEventListener(name, stop, { passive: true })
  observer.observe(content)
  return stop
}
