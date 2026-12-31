/** Only short user-facing JSON messages from client errors belong in the UI. */
export async function backendDetail(response: Response, fallback: string) {
  if (response.status >= 500) return fallback
  try {
    const body = await response.json()
    const detail = body?.detail ?? body?.error
    if (typeof detail !== "string" || !detail.trim() || detail.length > 500 || /^[\s]*[<{[]/.test(detail)) return fallback
    return detail.trim()
  } catch {
    return fallback
  }
}
