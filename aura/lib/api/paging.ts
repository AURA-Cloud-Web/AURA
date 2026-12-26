/** The largest page the backend returns. */
const MAX_LIMIT = 200

/**
 * The query that reloads as much of a list as is already on screen, so a live
 * update does not close the pages someone opened. The first page needs none.
 */
export function reloadQuery(shown: number, firstPage: number): string {
  return shown > firstPage ? `?limit=${Math.min(shown, MAX_LIMIT)}` : ""
}

/** Adds a page to a list, without repeating a record that moved between pages. */
export function appendPage<T>(shown: T[], page: T[], id: (item: T) => unknown): T[] {
  const known = new Set(shown.map(id))
  return [...shown, ...page.filter((item) => !known.has(id(item)))]
}
