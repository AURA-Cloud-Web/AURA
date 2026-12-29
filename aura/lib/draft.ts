import { useEffect, useRef } from "react"

const DAY_MS = 86_400_000
const KEEP_DAYS = 7

/** Where a draft is kept: per account, so a shared computer shows nobody else's. */
export const draftKey = (scope: string, what: string) => `aura-draft-v1:${what}:${encodeURIComponent(scope)}`

function read(key: string): string {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "null") as { text?: unknown; at?: unknown } | null
    if (typeof saved?.text !== "string" || typeof saved.at !== "number") return ""
    if (Date.now() - saved.at < KEEP_DAYS * DAY_MS) return saved.text
    localStorage.removeItem(key)
  } catch {
    // Unreadable or no storage: as if there were none.
  }
  return ""
}

function write(key: string, text: string) {
  try {
    if (text) localStorage.setItem(key, JSON.stringify({ text, at: Date.now() }))
    else localStorage.removeItem(key)
  } catch {
    // No storage, no drafts. Typing still works.
  }
}

/**
 * Keeps what someone is typing on this device, and hands it back once when they return.
 * `text` is the whole draft, "" when there is nothing worth keeping. No key means not yet.
 */
export function useDraft(key: string | null, text: string, restore: (saved: string) => void) {
  const opened = useRef<string | null>(null)
  useEffect(() => {
    if (!key) return
    if (opened.current !== key) {
      opened.current = key
      const saved = text ? "" : read(key)
      if (saved) return restore(saved)
    }
    write(key, text)
    // Only when the draft changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, text])
}

/** For a form with several fields. Fields left at their first value don't make a draft. */
export function useFormDraft<Fields extends Record<string, string>>(
  key: string | null, fields: Fields, first: Fields, restore: (saved: Fields) => void,
) {
  const changed = Object.keys(fields).some((name) => fields[name].trim() !== first[name])
  useDraft(key, changed ? JSON.stringify(fields) : "", (saved) => {
    try {
      const parsed = JSON.parse(saved) as Record<string, unknown>
      const valid = Object.keys(first).every((name) => typeof parsed[name] === "string")
      if (valid) restore(parsed as Fields)
    } catch {
      // Not ours.
    }
  })
}
