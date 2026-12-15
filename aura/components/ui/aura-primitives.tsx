"use client"

import type { ReactNode } from "react"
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
        "rounded-2xl border border-[#E2E8F0] bg-white shadow-[0_1px_3px_rgba(23,37,84,0.04),0_8px_24px_-16px_rgba(23,37,84,0.08)]",
        padding === "sm" && "p-4",
        padding === "md" && "p-5",
        padding === "lg" && "p-6",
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
    <div className={cn("flex items-center justify-between gap-3", className)}>
      <div className="flex min-w-0 items-center gap-2.5">
        {icon ? (
          <span className="inline-flex size-8 shrink-0 items-center justify-center rounded-xl bg-[#EFF6FF] text-[#2563EB] ring-1 ring-blue-100">
            {icon}
          </span>
        ) : null}
        <div className="min-w-0">
          <h2 className="truncate text-sm font-semibold tracking-tight text-[#172554]">{title}</h2>
          {subtitle ? <p className="truncate text-xs text-[#64748B]">{subtitle}</p> : null}
        </div>
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  )
}

type StatusTone = "blue" | "success" | "warning" | "error" | "neutral"

const TONE_STYLES: Record<StatusTone, string> = {
  blue: "border-blue-200 bg-[#EFF6FF] text-[#1D4ED8]",
  success: "border-emerald-200 bg-emerald-50 text-[#059669]",
  warning: "border-amber-200 bg-amber-50 text-[#D97706]",
  error: "border-red-200 bg-red-50 text-[#DC2626]",
  neutral: "border-[#E2E8F0] bg-[#F1F5F9] text-[#475569]",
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
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold",
        TONE_STYLES[tone],
        className,
      )}
    >
      {children}
    </span>
  )
}

interface KpiTileProps {
  label: string
  value: string
  detail?: string
  icon: ReactNode
  tone?: "blue" | "success" | "warning" | "neutral"
  onClick?: () => void
}

export function KpiTile({
  label,
  value,
  detail,
  icon,
  tone = "blue",
  onClick,
}: KpiTileProps) {
  const iconWrap =
    tone === "success"
      ? "bg-emerald-50 text-[#059669] ring-emerald-200/70"
      : tone === "warning"
        ? "bg-amber-50 text-[#D97706] ring-amber-200/70"
        : tone === "neutral"
          ? "bg-[#F1F5F9] text-[#475569] ring-[#E2E8F0]"
          : "bg-[#EFF6FF] text-[#2563EB] ring-blue-200/70"

  const inner = (
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0 flex-1">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
          {label}
        </p>
        <p className="mt-1 truncate text-base font-bold tracking-tight text-[#172554]">
          {value}
        </p>
        {detail ? (
          <p className="mt-0.5 truncate text-xs text-[#64748B]">{detail}</p>
        ) : null}
      </div>
      <span
        className={cn(
          "inline-flex size-9 shrink-0 items-center justify-center rounded-xl ring-1",
          iconWrap,
        )}
      >
        {icon}
      </span>
    </div>
  )

  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        className="w-full rounded-2xl border border-[#E2E8F0] bg-white p-4 text-left shadow-[0_1px_2px_rgba(23,37,84,0.04)] transition-all hover:-translate-y-0.5 hover:border-[#93C5FD] hover:shadow-[0_10px_24px_-14px_rgba(37,99,235,0.2)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563EB]/30"
      >
        {inner}
      </button>
    )
  }

  return (
    <div className="rounded-2xl border border-[#E2E8F0] bg-white p-4 shadow-[0_1px_2px_rgba(23,37,84,0.04)]">
      {inner}
    </div>
  )
}
