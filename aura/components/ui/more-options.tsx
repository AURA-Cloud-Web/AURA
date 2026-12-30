import type { ReactNode } from "react"
import { ChevronRight } from "lucide-react"

/** Settings most people never change, closed until someone looks for them. */
export function MoreOptions({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <details
      // A number out of range in here would otherwise stop the form with nothing to see.
      onInvalidCapture={(event) => { event.currentTarget.open = true }}
      className="group rounded-xl border border-border bg-aura-surface-subtle">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2.5 text-xs font-semibold text-aura-navy-soft [&::-webkit-details-marker]:hidden">
        <ChevronRight aria-hidden className="size-3.5 shrink-0 text-quiet transition-transform group-open:rotate-90" />
        <span className="whitespace-nowrap">{label}</span>
        {hint ? <span className="min-w-0 truncate font-normal text-aura-slate group-open:hidden">{hint}</span> : null}
      </summary>
      <div className="px-3 pb-3 pt-1">{children}</div>
    </details>
  )
}
