import { useCallback, useState } from "react"
import { useSearchParams } from "next/navigation"

/**
 * The open tab of a page, kept in the address as ?tab=, so it can be bookmarked,
 * shared and reloaded. The first tab needs no address of its own.
 */
export function useUrlTab<T extends string>(tabs: readonly T[]): [T, (tab: T) => void] {
  const asked = useSearchParams().get("tab")
  const named = (value: string | null) => tabs.find((tab) => tab === value) ?? tabs[0]
  const [open, setOpen] = useState(() => named(asked))

  // A link to another tab of this same page changes the address and nothing else.
  const [followed, setFollowed] = useState(asked)
  if (asked !== followed) {
    setFollowed(asked)
    setOpen(named(asked))
  }

  const first = tabs[0]
  const select = useCallback((tab: T) => {
    setOpen(tab)
    const url = new URL(window.location.href)
    if (tab === first) url.searchParams.delete("tab")
    else url.searchParams.set("tab", tab)
    window.history.replaceState(null, "", url)
  }, [first])

  return [open, select]
}
