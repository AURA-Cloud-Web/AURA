import type { ReactNode } from "react"
import { cn } from "@/lib/utils"

/** One choice of a radio group, with what it means. */
export function OptionCard({ name, checked, disabled, onSelect, title, children }: {
  name: string
  checked: boolean
  disabled?: boolean
  onSelect: () => void
  title: string
  children: ReactNode
}) {
  return (
    <label className={cn(
        "flex w-full cursor-pointer has-[:focus-visible]:outline-2 items-start gap-3 rounded-xl border p-3.5 text-left transition-colors",
        checked ? "border-hover-line bg-accent" : "border-border hover:border-input hover:bg-muted",
      )}
    >
      <input className="sr-only" type="radio" name={name} disabled={disabled} checked={checked} aria-checked={checked} onChange={onSelect} />
      <span
        aria-hidden="true"
        className={cn("mt-0.5 size-4 shrink-0 rounded-full border bg-card", checked ? "border-[5px] border-primary" : "border-[var(--field-line)]")}
      />
      <span className="min-w-0">
        <span className="block text-sm font-semibold text-foreground">{title}</span>
        <span className="mt-0.5 block text-pretty text-sm text-aura-slate">{children}</span>
      </span>
    </label>
  )
}
