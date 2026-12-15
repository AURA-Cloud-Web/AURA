"use client"

import type { ReactNode } from "react"
import Link from "next/link"
import {
  MessageSquare,
  LayoutDashboard,
  Settings,
  ArrowLeft,
  CalendarCheck2,
  KeyRound,
  ShieldAlert,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { BrandMark } from "@/components/ui/brand-mark"

interface WorkspaceShellProps {
  title: string
  subtitle?: string
  badge?: string
  /** Optional header right-side actions (e.g., toggles, quick links). */
  headerActions?: ReactNode
  /** Optional secondary sidebar or top section nav inside the workspace. */
  subNav?: ReactNode
  /** Optional max width class for the main scrollable content. */
  contentClassName?: string
  /** Whether to show settings sub-links in the left rail. */
  section: "dashboard" | "settings"
  /** Optional active route href to highlight in navigation without requiring usePathname. */
  activeHref?: string
  /** Show calendar settings link when user is student or faculty. */
  showCalendarSettings?: boolean
  children: ReactNode
}

export function WorkspaceShell({
  title,
  subtitle,
  badge,
  headerActions,
  subNav,
  contentClassName,
  section,
  activeHref,
  showCalendarSettings = true,
  children,
}: WorkspaceShellProps) {
  const pathname = activeHref ?? (section === "dashboard" ? "/dashboard" : "/settings")

  const navItems = [
    { href: "/", label: "AI Assistant", icon: MessageSquare, active: pathname === "/" },
    { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard, active: pathname.startsWith("/dashboard") },
    { href: "/settings", label: "Settings", icon: Settings, active: pathname.startsWith("/settings") },
  ]

  const settingsSubItems = [
    { href: "/settings", label: "Overview", icon: Settings, active: pathname === "/settings" },
    ...(showCalendarSettings
      ? [
          {
            href: "/settings/calendar",
            label: "Calendar & Scheduling",
            icon: CalendarCheck2,
            active: pathname === "/settings/calendar",
          },
        ]
      : []),
    {
      href: "/settings/api-keys",
      label: "API Keys & Quota",
      icon: KeyRound,
      active: pathname === "/settings/api-keys",
    },
    {
      href: "/settings/privacy",
      label: "Privacy & Sharing",
      icon: ShieldAlert,
      active: pathname === "/settings/privacy",
    },
  ]

  return (
    <div className="flex h-[100dvh] w-full overflow-hidden bg-[#F7F9FC] text-[#1E293B]">
      {/* Desktop Left Navigation Rail */}
      <aside className="hidden w-64 shrink-0 flex-col border-r border-[#E2E8F0] bg-white md:flex">
        <div className="flex h-16 items-center gap-2.5 border-b border-[#E2E8F0] px-5">
          <Link href="/" className="flex items-center gap-2.5">
            <BrandMark className="size-8" />
            <div className="flex flex-col leading-tight">
              <span className="text-[15px] font-bold tracking-tight text-[#172554]">AURA</span>
              <span className="text-[10px] font-medium text-[#64748B]">DAU AI Platform</span>
            </div>
          </Link>
        </div>

        <nav className="chat-v2-scroll flex-1 overflow-y-auto px-3 py-4" aria-label="Workspace navigation">
          <p className="mb-2 px-3 text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
            Workspace
          </p>
          <div className="space-y-1">
            {navItems.map(({ href, label, icon: Icon, active }) => (
              <Link
                key={href}
                href={href}
                className={cn(
                  "flex items-center gap-2.5 rounded-xl px-3 py-2 text-sm font-medium transition-colors",
                  active
                    ? "bg-[#EFF6FF] text-[#1D4ED8] ring-1 ring-blue-200/70"
                    : "text-[#475569] hover:bg-[#F1F5F9] hover:text-[#172554]",
                )}
              >
                <Icon className={cn("size-4 shrink-0", active ? "text-[#2563EB]" : "text-[#64748B]")} />
                {label}
              </Link>
            ))}
          </div>

          {section === "settings" ? (
            <div className="mt-6">
              <p className="mb-2 px-3 text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                Preferences
              </p>
              <div className="space-y-1">
                {settingsSubItems.map(({ href, label, icon: Icon, active }) => (
                  <Link
                    key={href}
                    href={href}
                    className={cn(
                      "flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors",
                      active
                        ? "bg-[#EFF6FF] text-[#1D4ED8] ring-1 ring-blue-200/60"
                        : "text-[#64748B] hover:bg-[#F1F5F9] hover:text-[#172554]",
                    )}
                  >
                    <Icon className={cn("size-3.5 shrink-0", active ? "text-[#2563EB]" : "text-[#64748B]")} />
                    {label}
                  </Link>
                ))}
              </div>
            </div>
          ) : null}
        </nav>

        <div className="border-t border-[#E2E8F0] p-3">
          <Link
            href="/"
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-2 text-xs font-semibold text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
          >
            <ArrowLeft className="size-3.5" />
            Back to Chat
          </Link>
        </div>
      </aside>

      {/* Main Content Pane (Single Viewport with Internal Scrolling) */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="shrink-0 border-b border-[#E2E8F0] bg-white/95 px-4 py-3 backdrop-blur-md md:px-7 md:py-3.5">
          <div className="mx-auto flex w-full max-w-6xl items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-3">
              <Link href="/" className="md:hidden" aria-label="Back to Chat">
                <BrandMark className="size-8" />
              </Link>
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <h1 className="truncate text-base font-bold tracking-tight text-[#172554] md:text-lg">
                    {title}
                  </h1>
                  {badge ? (
                    <span className="hidden rounded-full border border-blue-200 bg-[#EFF6FF] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-[#1D4ED8] sm:inline-flex">
                      {badge}
                    </span>
                  ) : null}
                </div>
                {subtitle ? (
                  <p className="truncate text-xs text-[#64748B]">{subtitle}</p>
                ) : null}
              </div>
            </div>

            {headerActions ? (
              <div className="flex shrink-0 items-center gap-2">{headerActions}</div>
            ) : null}
          </div>

          {/* Mobile Settings Sub-Nav Pills */}
          {section === "settings" ? (
            <div className="mt-3 flex gap-1.5 overflow-x-auto pb-0.5 md:hidden">
              {settingsSubItems.map(({ href, label, icon: Icon, active }) => (
                <Link
                  key={href}
                  href={href}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                    active
                      ? "bg-[#2563EB] text-white shadow-xs"
                      : "border border-[#E2E8F0] bg-[#F7F9FC] text-[#475569]",
                  )}
                >
                  <Icon className="size-3.5" />
                  {label}
                </Link>
              ))}
            </div>
          ) : null}

          {subNav ? (
            <div className="mx-auto mt-3 w-full max-w-6xl">{subNav}</div>
          ) : null}
        </header>

        <main
          id="main-content"
          className="chat-v2-scroll flex-1 overflow-y-auto px-4 py-5 pb-24 md:px-7 md:py-5 md:pb-8"
        >
          <div className={cn("mx-auto w-full max-w-6xl", contentClassName)}>{children}</div>
        </main>
      </div>

      {/* Mobile Bottom Navigation Bar */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-40 flex h-16 items-center justify-around border-t border-[#E2E8F0] bg-white/95 px-2 backdrop-blur-md md:hidden"
      >
        {navItems.map(({ href, label, icon: Icon, active }) => (
          <Link
            key={href}
            href={href}
            className={cn(
              "flex flex-1 flex-col items-center justify-center gap-1 rounded-xl py-1.5 text-[11px] font-semibold transition-colors",
              active ? "text-[#2563EB]" : "text-[#64748B]",
            )}
          >
            <span
              className={cn(
                "flex h-7 w-12 items-center justify-center rounded-full transition-colors",
                active && "bg-[#EFF6FF]",
              )}
            >
              <Icon className="size-4" />
            </span>
            <span>{label === "AI Assistant" ? "Chat" : label}</span>
          </Link>
        ))}
      </nav>
    </div>
  )
}
