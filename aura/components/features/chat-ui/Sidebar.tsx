"use client"

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react"
import { Dialog } from "@/components/ui/dialog"
import { useRouter } from "next/navigation"
import {
  MessageSquare,
  Plus,
  Trash2,
  LogOut,
  Headset,
  Megaphone,
  LayoutDashboard,
  Settings,
  PanelLeftClose,
  ChevronUp,
  Pencil,
  Bug,
  Search,
  X,
} from "lucide-react"
import { signOutHere } from "@/lib/sign-out"
import { cn } from "@/lib/utils"
import type { ChatThread, StudentProfile } from "@/lib/chat-types"
import { useSession } from "next-auth/react"
import { BrandMark } from "@/components/ui/brand-mark"

interface SidebarProps {
  threads: ChatThread[]
  activeThreadId: string | null
  onSelectThread: (id: string) => void
  onNewChat: () => void
  onDeleteThread: (id: string) => void
  onDeleteAll: () => void
  onOpenProfile: () => void
  onOpenBugReport: () => void
  studentProfile: StudentProfile
  mobileOpen: boolean
  onCloseMobile: () => void
  collapsed: boolean
  onCollapse: () => void
}

interface ThreadGroup {
  label: string
  threads: ChatThread[]
}

const DAY_MS = 24 * 60 * 60 * 1000

function groupThreadsByRecency(threads: ChatThread[]): ThreadGroup[] {
  const now = new Date()
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const startOfYesterday = startOfToday - DAY_MS
  const startOf7Days = startOfToday - 7 * DAY_MS

  const groups: ThreadGroup[] = [
    { label: "Today", threads: [] },
    { label: "Yesterday", threads: [] },
    { label: "Previous 7 days", threads: [] },
    { label: "Older", threads: [] },
  ]

  for (const thread of threads) {
    const ts = thread.updatedAt ?? 0
    if (ts >= startOfToday) groups[0].threads.push(thread)
    else if (ts >= startOfYesterday) groups[1].threads.push(thread)
    else if (ts >= startOf7Days) groups[2].threads.push(thread)
    else groups[3].threads.push(thread)
  }

  return groups.filter((g) => g.threads.length > 0)
}

function getInitials(name: string): string {
  const cleaned = name.trim()
  if (!cleaned) return "AU"
  const parts = cleaned.split(/\s+/).filter(Boolean)
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase()
  return cleaned.slice(0, 2).toUpperCase()
}

export function Sidebar(props: SidebarProps) {
  return (
    <>
      <aside
        className={cn(
          "hidden shrink-0 overflow-hidden border-r border-border bg-sidebar transition-[width] duration-300 ease-in-out lg:block",
          props.collapsed ? "lg:w-0 lg:border-r-0" : "lg:w-[272px]",
        )}
        inert={props.collapsed}
        aria-hidden={props.collapsed}
      >
        <div className="h-full w-[272px]">
          <SidebarContent {...props} />
        </div>
      </aside>

      {props.mobileOpen && (
        <Dialog label="Your chats" onClose={props.onCloseMobile}
          className="m-0 h-dvh max-h-dvh w-[min(88vw,20rem)] shadow-2xl">
          <SidebarContent {...props} isMobileDrawer />
        </Dialog>
      )}
    </>
  )
}

function SidebarContent({
  threads,
  activeThreadId,
  onSelectThread,
  onNewChat,
  onDeleteThread,
  onDeleteAll,
  onOpenProfile,
  onOpenBugReport,
  studentProfile,
  onCloseMobile,
  onCollapse,
  isMobileDrawer = false,
}: SidebarProps & { isMobileDrawer?: boolean }) {
  const { data: session } = useSession()
  const [searchQuery, setSearchQuery] = useState("")
  const isGuest = !session?.user || session.user.role === "guest"
  const displayName = !isGuest && session?.user
    ? studentProfile.name || session.user.name || "User"
    : "Guest"
  const displayEmail = isGuest ? "Public questions only" : session?.user?.email ?? ""

  const filteredThreads = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return threads
    return threads.filter((t) => t.title.toLowerCase().includes(q))
  }, [threads, searchQuery])

  const groupedThreads = useMemo(() => groupThreadsByRecency(filteredThreads), [filteredThreads])

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-sidebar">
      <div className="flex h-16 shrink-0 items-center justify-between px-4">
        <div className="flex items-center gap-2.5">
          <BrandMark className="size-9" />
          <span className="text-xl font-bold tracking-tight text-aura-navy">AURA</span>
        </div>
        {isMobileDrawer ? (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close menu"
            className="inline-flex shrink-0 rounded-lg p-1.5 text-quiet transition-colors hover:bg-muted hover:text-aura-navy"
          >
            <X className="size-4" />
          </button>
        ) : (
          <button
            type="button"
            onClick={onCollapse}
            aria-label="Hide sidebar"
            title="Hide sidebar"
            className="hidden shrink-0 rounded-lg p-1.5 text-quiet transition-colors hover:bg-muted hover:text-aura-navy active:scale-95 lg:inline-flex"
          >
            <PanelLeftClose className="size-4" />
          </button>
        )}
      </div>

      {/* Primary Action & Workspace Navigation */}
      <div className="shrink-0 space-y-3 border-b border-border/80 px-3 py-3">
        <button
          type="button"
          onClick={() => {
            setSearchQuery("")
            onNewChat()
            onCloseMobile()
          }}
          className="flex h-11 w-full items-center justify-start gap-2.5 rounded-xl bg-primary px-4 text-sm font-semibold text-primary-foreground shadow-sm transition-colors hover:bg-action-hover active:scale-[0.985]"
        >
          <Plus className="size-4 stroke-[2.25]" />
          New chat
        </button>

        {/* On a phone these are in the bar at the bottom. */}
        {session?.user && !isGuest && !isMobileDrawer ? (
          <div>
            <p className="mb-1 px-2 text-xs font-semibold text-aura-slate">
              Workspace
            </p>
            <div className="space-y-0.5">
              <a
                href="/dashboard"
                onClick={onCloseMobile}
                className="group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium text-aura-navy-soft transition-colors hover:bg-card hover:text-aura-navy hover:shadow-[0_1px_2px_rgba(23,37,84,0.04)]"
              >
                <LayoutDashboard className="size-4 shrink-0 text-quiet transition-colors group-hover:text-aura-cobalt" />
                Dashboard
              </a>
              {session.user.role === "student" ? (
                <a
                  href="/pulse"
                  onClick={onCloseMobile}
                  className="group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium text-aura-navy-soft transition-colors hover:bg-card hover:text-aura-navy hover:shadow-[0_1px_2px_rgba(23,37,84,0.04)]"
                >
                  <Megaphone className="size-4 shrink-0 text-quiet transition-colors group-hover:text-aura-cobalt" />
                  Campus Pulse
                </a>
              ) : null}
              {session.user.role !== "admin" ? (
                <a
                  href="/book"
                  onClick={onCloseMobile}
                  className="group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium text-aura-navy-soft transition-colors hover:bg-card hover:text-aura-navy hover:shadow-[0_1px_2px_rgba(23,37,84,0.04)]"
                >
                  <Headset className="size-4 shrink-0 text-quiet transition-colors group-hover:text-aura-cobalt" />
                  Booking assistant
                </a>
              ) : null}
              <a
                href="/settings"
                onClick={onCloseMobile}
                className="group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium text-aura-navy-soft transition-colors hover:bg-card hover:text-aura-navy hover:shadow-[0_1px_2px_rgba(23,37,84,0.04)]"
              >
                <Settings className="size-4 shrink-0 text-quiet transition-colors group-hover:text-aura-cobalt" />
                Settings
              </a>
            </div>
          </div>
        ) : null}

        {threads.length > 0 || searchQuery ? (
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-quiet" />
            <input
              type="search"
              name="history"
              autoComplete="off"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search chats…"
              aria-label="Filter conversations"
              className="h-10 w-full rounded-lg border border-border bg-card pl-8 pr-2.5 text-xs text-aura-navy-soft outline-none transition-colors placeholder:text-aura-slate focus:border-aura-cobalt focus:ring-2 focus:ring-blue-500/15"
            />
          </div>
        ) : null}
      </div>

      {/* Scrollable Conversation History */}
      <nav
        aria-label="Conversation history"
        className="chat-v2-scroll min-h-24 flex-1 overflow-y-auto px-3 py-3"
      >
        {threads.length === 0 ? (
          <div className="px-2 pt-2 text-sm text-aura-slate">
            <p className="mb-2 font-semibold text-aura-navy-soft">Recent chats</p>
            <p className="text-pretty text-xs leading-relaxed">Your conversations will appear here after your first question.</p>
          </div>
        ) : groupedThreads.length === 0 ? (
          <div className="rounded-lg border border-dashed border-input bg-card/60 px-3 py-4 text-center text-xs text-quiet">
            No matching conversations.
          </div>
        ) : (
          groupedThreads.map((group) => (
            <div key={group.label} className="mb-4 last:mb-0">
              <p className="mb-1 px-2 text-xs font-semibold text-aura-slate">
                {group.label}
              </p>
              <div className="space-y-0.5">
                {group.threads.map((thread) => {
                  const active = thread.id === activeThreadId
                  return (
                    <div
                      key={thread.id}
                      className={cn(
                        "group relative flex items-center gap-1.5 rounded-lg pl-2.5 pr-1 py-0.5 text-xs transition-colors duration-150",
                        active
                          ? "bg-accent font-semibold text-aura-cobalt-hover ring-1 ring-blue-200/70"
                          : "text-aura-slate hover:bg-card hover:text-aura-navy",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          if (!active) onSelectThread(thread.id)
                          onCloseMobile()
                        }}
                        aria-current={active ? "page" : undefined}
                        title={thread.title}
                        className="flex min-h-10 min-w-0 flex-1 items-center gap-2 text-left"
                      >
                        <MessageSquare
                          className={cn(
                            "size-3.5 shrink-0",
                            active ? "text-aura-cobalt" : "text-quiet group-hover:text-quiet",
                          )}
                        />
                        <span className="truncate">{thread.title}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          onDeleteThread(thread.id)
                          // The open drawer covers the page, and with it the Undo.
                          if (isMobileDrawer) onCloseMobile()
                        }}
                        aria-label={`Delete ${thread.title}`}
                        className="shrink-0 rounded-md p-2.5 text-aura-slate opacity-0 [@media(hover:none)]:opacity-100 transition-opacity hover:bg-red-50 hover:text-destructive group-hover:opacity-100 focus-visible:opacity-100 max-lg:opacity-100"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                  )
                })}
              </div>
            </div>
          ))
        )}
      </nav>

      {/* Docked Utility + Account Footer */}
      <div className="shrink-0 border-t border-border bg-card dark:bg-sidebar">
        <div className="px-2.5 pt-2">
          {threads.length > 0 ? (
            <button
              type="button"
              onClick={() => {
                onDeleteAll()
                onCloseMobile()
              }}
              className="flex min-h-9 w-full items-center gap-2 rounded-lg px-2.5 text-xs font-medium text-quiet transition-colors hover:bg-red-50 hover:text-destructive"
            >
              <Trash2 className="size-3.5 shrink-0" />
              Delete all chats
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => {
              onOpenBugReport()
              onCloseMobile()
            }}
            className="flex min-h-9 w-full items-center gap-2 rounded-lg px-2.5 text-xs font-medium text-quiet transition-colors hover:bg-aura-surface-subtle hover:text-aura-navy"
          >
            <Bug className="size-3.5 shrink-0 text-quiet" />
            Report a bug
          </button>
        </div>

        <AccountFooter
          displayName={displayName}
          displayEmail={displayEmail}
          role={isGuest ? undefined : session?.user?.role}
          department={session?.user?.role === "student" ? session.user.department : undefined}
          signedIn={Boolean(session?.user)}
          isGuest={isGuest}
          onOpenProfile={onOpenProfile}
          onCloseMobile={onCloseMobile}
        />
      </div>
    </div>
  )
}

interface AccountFooterProps {
  displayName: string
  displayEmail: string
  role?: string
  department?: string
  signedIn: boolean
  isGuest: boolean
  onOpenProfile: () => void
  onCloseMobile: () => void
}

function AccountFooter({
  displayName,
  displayEmail,
  role,
  department,
  signedIn,
  isGuest,
  onOpenProfile,
  onCloseMobile,
}: AccountFooterProps) {
  const router = useRouter()
  const [open, setOpen] = useState(false)
  const menuId = useId()
  const rootRef = useRef<HTMLDivElement>(null)
  const initials = isGuest ? "G" : getInitials(displayName)

  useEffect(() => {
    if (!open) return
    rootRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus()

    const onPointerDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault()
        setOpen(false)
        rootRef.current?.querySelector<HTMLButtonElement>("button[aria-haspopup]")?.focus()
      }
    }

    document.addEventListener("mousedown", onPointerDown)
    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("mousedown", onPointerDown)
      document.removeEventListener("keydown", onKeyDown)
    }
  }, [open])

  return (
    <div ref={rootRef} className="relative p-2.5"
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false) }}>
        {open && signedIn ? (
          <div
            id={menuId}
            role="menu"
            aria-label="Account menu"
            onKeyDown={(event) => {
              const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("button"))
              const index = items.indexOf(document.activeElement as HTMLButtonElement)
              if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault()
                items[(index + (event.key === "ArrowUp" ? -1 : 1) + items.length) % items.length]?.focus()
              }
            }}
            className="absolute bottom-[calc(100%-0.125rem)] left-2.5 right-2.5 z-20 overflow-hidden rounded-xl border border-border bg-card shadow-[0_14px_34px_-12px_rgba(23,37,84,0.18)]"
          >
            {!isGuest ? (
              <>
                <MenuItem
                  icon={<Pencil className="size-4" />}
                  label="Edit profile"
                  onClick={() => {
                    setOpen(false)
                    onCloseMobile()
                    onOpenProfile()
                  }}
                />
                <div className="h-px bg-muted" />
              </>
            ) : null}
            <MenuItem
              icon={<LogOut className="size-4" />}
              label="Sign out"
              danger
              onClick={() => {
                setOpen(false)
                void signOutHere()
              }}
            />
          </div>
        ) : null}

      <button
        type="button"
        aria-haspopup={signedIn ? "menu" : undefined}
        aria-expanded={signedIn ? open : undefined}
        aria-controls={signedIn && open ? menuId : undefined}
        onClick={() => {
          if (!signedIn) {
            onCloseMobile()
            router.push("/login")
            return
          }
          setOpen((prev) => !prev)
        }}
        className="flex w-full items-center gap-2.5 rounded-xl px-2 py-1.5 text-left transition-colors hover:bg-aura-surface-subtle"
      >
        <span className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-avatar text-2xs font-bold tracking-wide text-white shadow-2xs">
          {initials}
        </span>
        <span className="min-w-0 flex-1">
          <span
            suppressHydrationWarning
            className="flex items-center gap-1.5 truncate text-xs font-semibold text-aura-navy"
          >
            <span className="truncate">{displayName}</span>
            {role ? (
              <span className="inline-flex shrink-0 items-center rounded-md bg-accent px-1.5 py-0.5 text-2xs font-semibold capitalize text-aura-cobalt-hover ring-1 ring-blue-200/70">
                {role.replace("faculty_", "").replace("dean_", "dean ")}
              </span>
            ) : null}
          </span>
          <span suppressHydrationWarning className="block truncate text-2xs text-quiet">
            {department ? `${department}, ` : ""}
            {displayEmail}
          </span>
        </span>
        {signedIn ? (
          <ChevronUp
            className={cn(
              "size-4 shrink-0 text-quiet transition-transform",
              open ? "rotate-0" : "rotate-180",
            )}
          />
        ) : null}
      </button>
    </div>
  )
}

interface MenuItemProps {
  icon: ReactNode
  label: string
  onClick: () => void
  danger?: boolean
}

function MenuItem({ icon, label, onClick, danger }: MenuItemProps) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      className={cn(
        "flex w-full items-center gap-2.5 px-3.5 py-2.5 text-left text-xs font-medium transition-colors",
        danger
          ? "text-destructive hover:bg-red-50"
          : "text-aura-navy-soft hover:bg-aura-surface-subtle hover:text-aura-navy",
      )}
    >
      <span className={cn("shrink-0", danger ? "text-destructive" : "text-quiet")}>{icon}</span>
      {label}
    </button>
  )
}
