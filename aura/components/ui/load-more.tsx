import { Loader2 } from "lucide-react"

/** The button under a list that has another page. */
export function LoadMore({
  loading,
  onClick,
  children = "Load more",
}: {
  loading: boolean
  onClick: () => void
  children?: React.ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={loading}
      aria-busy={loading}
      className="mx-auto flex min-h-9 items-center gap-1.5 rounded-xl border border-border bg-card px-4 py-2 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-aura-cobalt hover:text-aura-cobalt disabled:opacity-60"
    >
      {loading && <Loader2 className="size-3 animate-spin" aria-hidden="true" />}
      {children}
    </button>
  )
}
