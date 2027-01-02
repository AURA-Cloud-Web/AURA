"use client"

import { useLayoutEffect, useRef, type ReactNode } from "react"
import Link from "next/link"
import { ChevronLeft } from "lucide-react"
import { cameByHistory, forgetPlace, returnToPlace, savedPlace, savePlace } from "@/lib/scroll-memory"
import { cn } from "@/lib/utils"
import { navItems } from "@/lib/workspace-nav"
import { BrandMark } from "@/components/ui/brand-mark"
import { MobileNav } from "@/components/ui/mobile-nav"
import { CommandPaletteButton } from "@/components/features/CommandPaletteHost"
import { ThemeToggle } from "@/components/ui/theme-toggle"
import { InstallAppButton, InstallPromptBanner } from "@/components/features/chat-ui/InstallPromptBanner"

interface WorkspaceShellProps {
  title: string
  subtitle?: string
  /** Small controls next to search and theme. On a phone they share one row with the title. */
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
  /** Campus Pulse is for students only. */
  showPulse?: boolean
  /** Link to /dashboard/admin, for people whose own dashboard is not the admin one. */
  showAdminLink?: boolean
  children: ReactNode
}

export function WorkspaceShell({
  title,
  subtitle,
  headerActions,
  subNav,
  contentClassName,
  section,
  activeHref,
  showCalendarSettings = true,
  showPulse = false,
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

  const items = navItems(pathname, { showCalendarSettings, showPulse, showAdminLink })

  const settingsPages = [
    ...(showCalendarSettings ? [{ href: "/settings/calendar", label: "Calendar" }] : []),
    { href: "/settings/api-keys", label: "API keys and limits" },
    { href: "/settings/security", label: "Security" },
    { href: "/settings/privacy", label: "Privacy" },
  ]
  const inSettingsPage = section === "settings" && pathname !== "/settings"

  return (
    <div className="flex h-[100dvh] w-full overflow-hidden bg-background text-aura-navy-soft">
      {/* Desktop Left Navigation Rail */}
      <aside className="hidden w-[272px] shrink-0 flex-col border-r border-aura-border bg-sidebar lg:flex">
        <div className="flex h-16 items-center gap-2.5 border-b border-border px-5">
          <Link href="/" className="flex items-center gap-2.5">
            <BrandMark className="size-8" />
            <span className="text-xl font-bold tracking-tight text-aura-navy">AURA</span>
          </Link>
        </div>

        <nav className="chat-v2-scroll flex-1 overflow-y-auto px-3 py-4" aria-label="Workspace navigation">
          <div className="space-y-1">
            {items.map(({ href, label, icon: Icon, active }) => (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex min-h-10 items-center gap-3 rounded-lg px-3 text-sm font-medium transition-colors",
                  active
                    ? "bg-accent text-accent-foreground"
                    : "text-aura-slate hover:bg-muted hover:text-aura-navy",
                )}
              >
                <Icon className={cn("size-[18px] shrink-0", active ? "text-accent-foreground" : "text-quiet")} />
                {label}
              </Link>
            ))}
          </div>

          {section === "settings" ? (
            <div className="ml-5 mt-1 border-l border-border pl-3">
              <div className="space-y-0.5">
                {settingsPages.map(({ href, label }) => (
                  <Link
                    key={href}
                    href={href}
                    aria-current={pathname === href ? "page" : undefined}
                    className={cn(
                      "flex min-h-9 items-center rounded-lg px-3 text-sm transition-colors",
                      pathname === href
                        ? "font-medium text-foreground"
                        : "text-quiet hover:bg-muted hover:text-aura-navy",
                    )}
                  >
                    {label}
                  </Link>
                ))}
              </div>
            </div>
          ) : null}
        </nav>
      </aside>

      {/* Main Content Pane (Single Viewport with Internal Scrolling) */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className={cn("shrink-0 border-b border-border bg-background px-4 pt-2.5 md:px-7 md:pt-3.5", subNav ? "pb-0" : "pb-2.5 md:pb-3.5")}>
          <div className="mx-auto flex w-full max-w-6xl items-center justify-between gap-2 md:gap-3">
            <div className="flex min-w-0 flex-1 items-center gap-2.5">
              {inSettingsPage ? (
                <Link href="/settings" aria-label="Back to Settings" className="-ml-2.5 inline-flex size-11 shrink-0 items-center justify-center rounded-lg text-aura-slate hover:bg-muted hover:text-foreground lg:hidden">
                  <ChevronLeft className="size-5" />
                </Link>
              ) : (
                <Link href="/" className="inline-flex size-11 shrink-0 items-center justify-center lg:hidden" aria-label="AURA home">
                  <BrandMark className="size-8" />
                </Link>
              )}
              <div className="min-w-0">
                {inSettingsPage && (
                  <nav aria-label="Breadcrumb" className="mb-0.5 hidden items-center gap-2 text-xs text-quiet lg:flex">
                    <Link href="/" className="hover:underline">Home</Link>
                    <span aria-hidden="true">/</span>
                    <Link href="/settings" className="hover:underline">Settings</Link>
                    <span className="sr-only" aria-current="page">{title}</span>
                  </nav>
                )}
                <h1 className="truncate text-lg font-semibold leading-tight tracking-tight text-aura-navy md:text-xl">
                  {title}
                </h1>
                {subtitle ? (
                  <p className="mt-0.5 truncate text-xs text-aura-slate max-md:hidden md:text-sm">{subtitle}</p>
                ) : null}
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-0.5 md:gap-1.5">
              {headerActions}
              <InstallAppButton />
              <CommandPaletteButton />
              <ThemeToggle />
            </div>
          </div>

          {subNav ? (
            <div className="mx-auto mt-1 w-full max-w-6xl md:mt-2">{subNav}</div>
          ) : null}
        </header>

        <main
          ref={mainRef}
          id="main-content"
          className="chat-v2-scroll flex-1 overflow-y-auto px-4 py-5 pb-[calc(6rem+env(safe-area-inset-bottom))] md:px-7 md:py-7 lg:pb-12"
        >
          <div className={cn("mx-auto w-full max-w-6xl", contentClassName)}>
            {section === "dashboard" ? <InstallPromptBanner inline className="mb-4" /> : null}
            {children}
          </div>
        </main>
      </div>

      {/* Mobile Bottom Navigation Bar */}
      <MobileNav items={items} className="fixed inset-x-0 bottom-0" />
    </div>
  )
}
