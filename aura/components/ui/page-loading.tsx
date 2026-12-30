import { Loader2 } from "lucide-react"

/** While AURA finds out who is signed in. */
export function PageLoading() {
  return (
    <div role="status" className="flex h-dvh items-center justify-center bg-background">
      <Loader2 className="size-7 animate-spin text-aura-cobalt" aria-hidden="true" />
      <span className="sr-only">Loading…</span>
    </div>
  )
}
