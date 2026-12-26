import { cn } from "@/lib/utils"

const PULSE = "animate-pulse motion-reduce:animate-none"

/**
 * Grey blocks where cards are about to appear, close to their size, so the
 * page does not jump when they arrive. Screen readers hear the label instead.
 */
export function CardsSkeleton({
  label,
  count = 3,
  className,
  cardClassName = "h-36",
}: {
  label: string
  count?: number
  className?: string
  cardClassName?: string
}) {
  return (
    <div role="status" className={cn("space-y-3", className)}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: count }, (_, index) => (
        <div key={index} aria-hidden="true" className={cn("rounded-2xl border border-border bg-card p-4", cardClassName)}>
          <div className={cn("h-3.5 w-2/5 rounded bg-border", PULSE)} />
          <div className={cn("mt-3 h-3 w-4/5 rounded bg-subtle-line", PULSE)} />
          <div className={cn("mt-2 h-3 w-3/5 rounded bg-subtle-line", PULSE)} />
        </div>
      ))}
    </div>
  )
}

/** One grey line per row, for tables and plain lists. */
export function RowsSkeleton({ label, rows = 5, className }: { label: string; rows?: number; className?: string }) {
  return (
    <div role="status" className={cn("space-y-3 p-4", className)}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} aria-hidden="true" className={cn("h-8 rounded-lg bg-subtle-line", PULSE)} />
      ))}
    </div>
  )
}

/** A page with the site's side rail, a title and a few cards. */
export function PageSkeleton({ label }: { label: string }) {
  return (
    <div className="flex h-[100dvh] w-full bg-aura-canvas p-6 md:p-8">
      <div className="mx-auto w-full max-w-5xl space-y-6">
        <div aria-hidden="true" className={cn("h-7 w-48 rounded-xl bg-border", PULSE)} />
        <CardsSkeleton label={label} cardClassName="h-40" />
      </div>
    </div>
  )
}
