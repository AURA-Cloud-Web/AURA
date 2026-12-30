"use client"

import { useLayoutEffect, useRef, type ReactNode } from "react"
import Link from "next/link"
import {
  MessageSquare,
  LayoutDashboard,
  Settings,
  ArrowLeft,
  CalendarCheck2,
  Headset,
  KeyRound,
  Lock,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react"
import { cameByHistory, forgetPlace, returnToPlace, savedPlace, savePlace } from "@/lib/scroll-memory"
import { cn } from "@/lib/utils"
import { BrandMark } from "@/components/ui/brand-mark"
import { CommandPaletteButton } from "@/components/features/CommandPaletteHost"
import { ThemeToggle } from "@/components/ui/theme-toggle"

/** Shorter names for the narrow bar on phones. */
const MOBILE_LABELS: Record<string, string> = { "AI Assistant": "Chat", "Booking Assistant": "Book" }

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
  /** Show the booking assistant and calendar settings, which only students and faculty can use. */
  showCalendarSettings?: boolean
  /** Link to /dashboard/admin, for people whose own dashboard is not the admin one. */
  showAdminLink?: boolean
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
  showAdminLink = false,
  children,
}: WorkspaceShellProps) {
  // This box scrolls, not the page, so the browser can't bring it back on Back.
  const mainRef = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const el = mainRef.current
    if (!el) return
    const key = `page:${window.location.pathname}`
    const top = savedPlace(key)
    let stop = () => {}
    if (cameByHistory() && top !== undefined) stop = returnToPlace(el, top)
    else forgetPlace(key)
    const onScroll = () => savePlace(key, el.scrollTop)
    el.addEventListener("scroll", onScroll, { passive: true })
    return () => {
      stop()
      el.removeEventListener("scroll", onScroll)
    }
  }, [])

  const pathname = activeHref ?? (section === "dashboard" ? "/dashboard" : "/settings")

  const navItems = [
    { href: "/", label: "AI Assistant", icon: MessageSquare, active: pathname === "/" },
    { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard, active: pathname === "/dashboard" },
    ...(showCalendarSettings
      ? [{ href: "/book", label: "Booking Assistant", icon: Headset, active: pathname === "/book" }]
      : []),
    ...(showAdminLink
      ? [{ href: "/dashboard/admin", label: "Admin", icon: ShieldCheck, active: pathname === "/dashboard/admin" }]
      : []),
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
      href: "/settings/security",
      label: "Security",
      icon: Lock,
      active: pathname === "/settings/security",
    },
    {
      href: "/settings/privacy",
      label: "Privacy & Sharing",
      icon: ShieldAlert,
      active: pathname === "/settings/privacy",
    },
  ]

  return (
    <div className="flex h-[100dvh] w-full overflow-hidden bg-aura-surface-subtle text-aura-navy-soft dark:bg-background">
      {/* Desktop Left Navigation Rail */}
      <aside className="hidden w-[272px] shrink-0 flex-col border-r border-aura-border bg-sidebar lg:flex">
        <div className="flex h-16 items-center gap-2.5 border-b border-border px-5">
          <Link href="/" className="flex items-center gap-2.5">
            <BrandMark className="size-8" />
            <span className="text-xl font-bold tracking-tight text-aura-navy">AURA</span>
          </Link>
        </div>

        <nav className="chat-v2-scroll flex-1 overflow-y-auto px-3 py-4" aria-label="Workspace navigation">
          <p className="mb-2 px-3 text-xs font-semibold text-aura-slate">
            Workspace
          </p>
          <div className="space-y-1">
            {navItems.map(({ href, label, icon: Icon, active }) => (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-2.5 rounded-xl px-3 py-2 text-sm font-medium transition-colors",
                  active
                    ? "bg-accent text-aura-cobalt-hover ring-1 ring-blue-200/70"
                    : "text-aura-slate hover:bg-muted hover:text-aura-navy",
                )}
              >
                <Icon className={cn("size-4 shrink-0", active ? "text-aura-cobalt" : "text-quiet")} />
                {label}
              </Link>
            ))}
          </div>

          {section === "settings" ? (
            <div className="mt-6">
              <p className="mb-2 px-3 text-xs font-semibold text-aura-slate">
                Preferences
              </p>
              <div className="space-y-1">
                {settingsSubItems.map(({ href, label, icon: Icon, active }) => (
                  <Link
                    key={href}
                    href={href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors",
                      active
                        ? "bg-accent text-aura-cobalt-hover ring-1 ring-blue-200/60"
                        : "text-quiet hover:bg-muted hover:text-aura-navy",
                    )}
                  >
                    <Icon className={cn("size-3.5 shrink-0", active ? "text-aura-cobalt" : "text-quiet")} />
                    {label}
                  </Link>
                ))}
              </div>
            </div>
          ) : null}
        </nav>

        <div className="border-t border-border p-3">
          <Link
            href="/"
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
          >
            <ArrowLeft className="size-3.5" />
            Back to Chat
          </Link>
        </div>
      </aside>

      {/* Main Content Pane (Single Viewport with Internal Scrolling) */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="shrink-0 border-b border-border bg-card/95 px-4 py-3 backdrop-blur-md md:px-7 md:py-3.5">
          <div className="mx-auto flex w-full max-w-6xl flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 flex-1 items-center gap-3">
              <Link href="/" className="lg:hidden" aria-label="Back to Chat">
                <BrandMark className="size-8" />
              </Link>
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <h1 className="truncate text-base font-bold tracking-tight text-aura-navy md:text-lg">
                    {title}
                  </h1>
                  {badge ? (
                    <span className="hidden rounded-full border border-blue-200 bg-accent px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-aura-cobalt-hover sm:inline-flex">
                      {badge}
                    </span>
                  ) : null}
                </div>
                {subtitle ? (
                  <p className="text-pretty text-xs text-aura-slate">{subtitle}</p>
                ) : null}
              </div>
            </div>

            <div className={cn("flex max-w-full items-center gap-2", headerActions && "w-full justify-between md:w-auto")}>
              {headerActions}
              <CommandPaletteButton />
              <ThemeToggle />
            </div>
          </div>

          {/* Mobile Settings Sub-Nav Pills */}
          {section === "settings" ? (
            <div className="mt-3 flex gap-1.5 overflow-x-auto pb-0.5 lg:hidden">
              {settingsSubItems.map(({ href, label, icon: Icon, active }) => (
                <Link
                  key={href}
                  href={href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                    active
                      ? "bg-primary text-primary-foreground shadow-xs"
                      : "border border-border bg-aura-surface-subtle text-aura-slate",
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
          ref={mainRef}
          id="main-content"
          className="chat-v2-scroll flex-1 overflow-y-auto px-4 py-5 pb-[calc(6rem+env(safe-area-inset-bottom))] md:px-7 md:py-5 lg:pb-8"
        >
          <div className={cn("mx-auto w-full max-w-6xl", contentClassName)}>{children}</div>
        </main>
      </div>

      {/* Mobile Bottom Navigation Bar */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-40 flex h-[calc(4rem+env(safe-area-inset-bottom))] items-center justify-around pb-[env(safe-area-inset-bottom)] border-t border-border bg-card/95 px-2 backdrop-blur-md lg:hidden"
      >
        {navItems.map(({ href, label, icon: Icon, active }) => (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex flex-1 flex-col items-center justify-center gap-1 rounded-xl py-1.5 text-[11px] font-semibold transition-colors",
              active ? "text-aura-cobalt" : "text-quiet",
            )}
          >
            <span
              className={cn(
                "flex h-7 w-12 items-center justify-center rounded-full transition-colors",
                active && "bg-accent",
              )}
            >
              <Icon className="size-4" />
            </span>
            <span>{MOBILE_LABELS[label] ?? label}</span>
          </Link>
        ))}
      </nav>
    </div>
  )
}
