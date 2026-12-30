"use client"

import type { ReactNode } from "react"
import { AlertTriangle, Loader2, type LucideIcon } from "lucide-react"
import { cn } from "@/lib/utils"

interface SurfaceCardProps {
  children: ReactNode
  className?: string
  padding?: "none" | "sm" | "md" | "lg"
}

export function SurfaceCard({ children, className, padding = "md" }: SurfaceCardProps) {
  return (
    <div
      className={cn(
        "rounded-2xl border border-border bg-card",
        padding === "sm" && "p-4",
        padding === "md" && "p-4 sm:p-5",
        padding === "lg" && "p-5 sm:p-6",
        className,
      )}
    >
      {children}
    </div>
  )
}

interface SectionHeadingProps {
  icon?: ReactNode
  title: string
  subtitle?: string
  action?: ReactNode
  className?: string
}

export function SectionHeading({ icon, title, subtitle, action, className }: SectionHeadingProps) {
  return (
    <div className={cn("flex flex-wrap items-center justify-between gap-3", className)}>
      <div className="flex min-w-0 items-start gap-2.5">
        {icon ? <span className="mt-0.5 shrink-0 text-aura-cobalt">{icon}</span> : null}
        <div className="min-w-0">
          <h2 className="text-base font-semibold tracking-tight text-aura-navy">{title}</h2>
          {subtitle ? <p className="mt-0.5 text-pretty text-sm text-quiet">{subtitle}</p> : null}
        </div>
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  )
}

/** The top of a dashboard tab: what it is for, and what you can do here. */
export function PageHeading({
  title,
  description,
  refreshing = false,
  children,
}: {
  title: string
  description: string
  refreshing?: boolean
  children?: ReactNode
}) {
  return (
    <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
      <div className="min-w-0">
        <div className="flex items-center gap-3">
          <h2 className="text-lg font-semibold tracking-tight text-foreground">{title}</h2>
          {refreshing ? <Updating /> : null}
        </div>
        <p className="mt-1 max-w-prose text-pretty text-sm text-aura-slate">{description}</p>
      </div>
      {children ? <div className="flex shrink-0 flex-wrap items-center gap-2 max-sm:*:flex-1">{children}</div> : null}
    </div>
  )
}

export function Updating() {
  return (
    <span className="inline-flex items-center gap-1.5 text-2xs text-quiet">
      <Loader2 className="size-3 animate-spin" aria-hidden="true" /> Updating…
    </span>
  )
}

/** What went wrong, with a way to try again. */
export function ErrorNotice({ children, onRetry, retryLabel = "Retry", className }: {
  children: ReactNode
  onRetry?: () => void
  retryLabel?: string
  className?: string
}) {
  return (
    <div role="alert" className={cn("flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-destructive", className)}>
      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p className="min-w-0 flex-1">{children}</p>
      {onRetry ? (
        <button type="button" onClick={onRetry} className="-my-2 min-h-9 shrink-0 font-semibold underline underline-offset-2 hover:text-foreground">
          {retryLabel}
        </button>
      ) : null}
    </div>
  )
}

/** An empty list says what will be here and how to start. */
export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
}: {
  icon: LucideIcon
  title: string
  children: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center rounded-2xl border border-dashed border-input px-6 py-10 text-center">
      <Icon className="size-7 text-hover-line" strokeWidth={1.5} aria-hidden="true" />
      <p className="mt-3 text-base font-semibold text-foreground">{title}</p>
      <p className="mt-1 max-w-sm text-pretty text-sm text-aura-slate">{children}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  )
}

/** Choose which rows to see. One choice is no choice, so then it shows nothing. */
export function FilterChips<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: readonly { value: T; label: string }[]
  value: T
  onChange: (value: T) => void
}) {
  if (options.length < 3) return null
  return (
    <div role="group" aria-label={label} className="-mx-4 flex gap-1.5 overflow-x-auto px-4 py-0.5 [scrollbar-width:none] sm:mx-0 sm:flex-wrap sm:px-0">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
          className={cn(
            "h-8 shrink-0 rounded-full border px-3 text-xs font-medium transition-colors",
            value === option.value
              ? "border-transparent bg-accent text-accent-foreground"
              : "border-border text-aura-slate hover:border-hover-line hover:text-foreground",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

/** The tile a booking or an event is found by: its day. */
export function DateTile({ day, muted = false }: { day: string; muted?: boolean }) {
  const at = new Date(`${day}T00:00:00Z`)
  if (Number.isNaN(at.getTime())) return null
  const part = (options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("en-IN", { timeZone: "UTC", ...options }).format(at)
  return (
    <div
      aria-hidden="true"
      className={cn(
        "flex w-13 shrink-0 flex-col items-center self-start rounded-xl py-1.5 leading-none",
        muted ? "bg-muted text-quiet" : "bg-secondary text-secondary-foreground",
      )}
    >
      <span className="text-2xs font-medium">{part({ weekday: "short" })}</span>
      <span className="mt-0.5 text-xl font-semibold tabular-nums tracking-tight">{part({ day: "numeric" })}</span>
      <span className="mt-0.5 text-2xs font-medium">{part({ month: "short" })}</span>
    </div>
  )
}

export type StatusTone = "blue" | "success" | "warning" | "error" | "neutral"

const TONE_STYLES: Record<StatusTone, string> = {
  blue: "bg-accent text-aura-cobalt-hover",
  success: "bg-emerald-50 text-emerald-700",
  warning: "bg-amber-50 text-amber-800",
  error: "bg-red-50 text-destructive",
  neutral: "bg-muted text-aura-slate",
}

export function StatusPill({
  children,
  tone = "neutral",
  className,
}: {
  children: ReactNode
  tone?: StatusTone
  className?: string
}) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-2xs font-medium",
        TONE_STYLES[tone],
        className,
      )}
    >
      {children}
    </span>
  )
}

/** A few numbers side by side, in one card. */
export function Stats({ items, className }: {
  items: { label: string; value: ReactNode; note?: ReactNode; tone?: "success" | "warning" | "error" }[]
  className?: string
}) {
  const color = { success: "text-emerald-700", warning: "text-amber-700", error: "text-destructive" }
  return (
    <dl
      className={cn(
        "grid gap-px overflow-hidden rounded-2xl border border-border bg-border",
        items.length === 3 ? "sm:grid-cols-3" : "grid-cols-2 lg:grid-cols-4",
        className,
      )}
    >
      {items.map(({ label, value, note, tone }) => (
        <div key={label} className="flex min-w-0 flex-col bg-card p-4 sm:p-5">
          <dt className="text-sm text-aura-slate">{label}</dt>
          <dd className={cn("mt-1 text-xl font-semibold tabular-nums tracking-tight [overflow-wrap:anywhere] sm:text-2xl", tone ? color[tone] : "text-foreground")}>
            {value}
          </dd>
          {note ? <dd className="mt-1 text-xs text-quiet">{note}</dd> : null}
        </div>
      ))}
    </dl>
  )
}
