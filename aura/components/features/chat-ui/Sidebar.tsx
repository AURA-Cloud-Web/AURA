"use client"

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react"
import { useRouter } from "next/navigation"
import { AnimatePresence, motion } from "framer-motion"
import {
  MessageSquare,
  Plus,
  Trash2,
  LogOut,
  LayoutDashboard,
  Settings,
  PanelLeftClose,
  ChevronUp,
  Pencil,
  Bug,
  Search,
  X,
} from "lucide-react"
import { cn } from "@/lib/utils"
import type { ChatThread, StudentProfile } from "@/lib/chat-types"
import { useSession, signOut } from "next-auth/react"
import { BrandMark } from "@/components/ui/brand-mark"

interface SidebarProps {
  threads: ChatThread[]
  activeThreadId: string | null
  onSelectThread: (id: string) => void
  onNewChat: () => void
  onDeleteThread: (id: string) => void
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
          "hidden shrink-0 overflow-hidden border-r border-[#E2E8F0] bg-[#F7F9FC] transition-[width] duration-300 ease-in-out md:block",
          props.collapsed ? "md:w-0 md:border-r-0" : "md:w-[272px]",
        )}
        aria-hidden={props.collapsed}
      >
        <div className="h-full w-[272px]">
          <SidebarContent {...props} />
        </div>
      </aside>

      <AnimatePresence>
        {props.mobileOpen ? (
          <div className="fixed inset-0 z-50 md:hidden">
            <motion.div
              className="absolute inset-0 bg-[#172554]/35 backdrop-blur-xs"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={props.onCloseMobile}
              aria-hidden="true"
            />
            <motion.aside
              className="absolute inset-y-0 left-0 w-[min(86vw,19.5rem)] border-r border-[#E2E8F0] bg-[#F7F9FC] shadow-2xl"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 320, damping: 32 }}
            >
              <SidebarContent {...props} isMobileDrawer />
            </motion.aside>
          </div>
        ) : null}
      </AnimatePresence>
    </>
  )
}

function SidebarContent({
  threads,
  activeThreadId,
  onSelectThread,
  onNewChat,
  onDeleteThread,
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
  const displayName = session?.user
    ? studentProfile.name || session.user.name || "User"
    : "Guest Account"
  const displayEmail = session?.user ? (session.user.email ?? "") : "Sign in to get started"

  const filteredThreads = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return threads
    return threads.filter((t) => t.title.toLowerCase().includes(q))
  }, [threads, searchQuery])

  const groupedThreads = useMemo(() => groupThreadsByRecency(filteredThreads), [filteredThreads])

  return (
    <div className="flex h-full flex-col">
      {/* Brand header — flush 56px hairline with main chat header */}
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-[#E2E8F0] bg-white px-4">
        <div className="flex items-center gap-2.5">
          <BrandMark className="size-8" />
          <div className="flex flex-col leading-tight">
            <span className="text-[15px] font-bold tracking-tight text-[#172554]">AURA</span>
            <span className="text-[10px] font-medium text-[#64748B]">DAU AI Platform</span>
          </div>
        </div>
        {isMobileDrawer ? (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close menu"
            className="inline-flex shrink-0 rounded-lg p-1.5 text-[#64748B] transition-colors hover:bg-[#F1F5F9] hover:text-[#172554]"
          >
            <X className="size-4" />
          </button>
        ) : (
          <button
            type="button"
            onClick={onCollapse}
            aria-label="Hide sidebar"
            title="Hide sidebar"
            className="hidden shrink-0 rounded-lg p-1.5 text-[#64748B] transition-colors hover:bg-[#F1F5F9] hover:text-[#172554] active:scale-95 md:inline-flex"
          >
            <PanelLeftClose className="size-4" />
          </button>
        )}
      </div>

      {/* Primary Action & Workspace Navigation */}
      <div className="shrink-0 space-y-3 border-b border-[#E2E8F0]/80 px-3 py-3">
        <button
          type="button"
          onClick={() => {
            onNewChat()
            onCloseMobile()
          }}
          className="flex h-9 w-full items-center justify-center gap-2 rounded-lg bg-[#2563EB] px-3 text-[13px] font-semibold text-white shadow-[0_1px_2px_rgba(23,37,84,0.12)] transition-all hover:bg-[#1D4ED8] active:scale-[0.985]"
        >
          <Plus className="size-4 stroke-[2.25]" />
          New chat
        </button>

        {session?.user && !isGuest ? (
          <div>
            <p className="mb-1 px-2 text-[10px] font-semibold uppercase tracking-[0.08em] text-[#94A3B8]">
              Workspace
            </p>
            <div className="space-y-0.5">
              <a
                href="/dashboard"
                onClick={onCloseMobile}
                className="group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium text-[#334155] transition-colors hover:bg-white hover:text-[#172554] hover:shadow-[0_1px_2px_rgba(23,37,84,0.04)]"
              >
                <LayoutDashboard className="size-4 shrink-0 text-[#64748B] transition-colors group-hover:text-[#2563EB]" />
                Dashboard
              </a>
              <a
                href="/settings"
                onClick={onCloseMobile}
                className="group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium text-[#334155] transition-colors hover:bg-white hover:text-[#172554] hover:shadow-[0_1px_2px_rgba(23,37,84,0.04)]"
              >
                <Settings className="size-4 shrink-0 text-[#64748B] transition-colors group-hover:text-[#2563EB]" />
                Settings
              </a>
            </div>
          </div>
        ) : null}

        {threads.length > 3 ? (
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-[#94A3B8]" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search chats…"
              aria-label="Filter conversations"
              className="h-8 w-full rounded-lg border border-[#E2E8F0] bg-white pl-8 pr-2.5 text-xs text-[#1E293B] outline-none transition-colors placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:ring-2 focus:ring-blue-500/15"
            />
          </div>
        ) : null}
      </div>

      {/* Scrollable Conversation History */}
      <nav
        aria-label="Conversation history"
        className="chat-v2-scroll flex-1 overflow-y-auto px-3 py-3"
      >
        {threads.length === 0 ? (
          <div className="rounded-lg border border-dashed border-[#CBD5E1] bg-white/60 px-3 py-4 text-center text-xs text-[#64748B]">
            No conversations yet.
          </div>
        ) : groupedThreads.length === 0 ? (
          <div className="rounded-lg border border-dashed border-[#CBD5E1] bg-white/60 px-3 py-4 text-center text-xs text-[#64748B]">
            No matching conversations.
          </div>
        ) : (
          groupedThreads.map((group) => (
            <div key={group.label} className="mb-4 last:mb-0">
              <p className="mb-1 px-2 text-[10px] font-semibold uppercase tracking-[0.08em] text-[#94A3B8]">
                {group.label}
              </p>
              <div className="space-y-0.5">
                {group.threads.map((thread) => {
                  const active = thread.id === activeThreadId
                  return (
                    <div
                      key={thread.id}
                      className={cn(
                        "group relative flex items-center gap-1.5 rounded-lg px-2.5 py-2 text-[13px] transition-all duration-150",
                        active
                          ? "bg-[#EFF6FF] font-semibold text-[#1D4ED8] ring-1 ring-blue-200/70"
                          : "text-[#475569] hover:bg-white hover:text-[#172554]",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          onSelectThread(thread.id)
                          onCloseMobile()
                        }}
                        className="flex min-w-0 flex-1 items-center gap-2 text-left"
                      >
                        <MessageSquare
                          className={cn(
                            "size-3.5 shrink-0",
                            active ? "text-[#2563EB]" : "text-[#94A3B8] group-hover:text-[#64748B]",
                          )}
                        />
                        <span className="truncate">{thread.title}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteThread(thread.id)}
                        aria-label={`Delete ${thread.title}`}
                        className="shrink-0 rounded-md p-1 text-[#94A3B8] opacity-0 transition-opacity hover:bg-red-50 hover:text-[#DC2626] group-hover:opacity-100 focus-visible:opacity-100 max-md:opacity-100"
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
      <div className="shrink-0 border-t border-[#E2E8F0] bg-white">
        <div className="px-2.5 pt-2">
          <button
            type="button"
            onClick={() => {
              onOpenBugReport()
              onCloseMobile()
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs font-medium text-[#64748B] transition-colors hover:bg-[#F7F9FC] hover:text-[#172554]"
          >
            <Bug className="size-3.5 shrink-0 text-[#94A3B8]" />
            Report a Bug
          </button>
        </div>

        <AccountFooter
          displayName={displayName}
          displayEmail={displayEmail}
          role={session?.user?.role}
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
  const initials = useMemo(() => getInitials(displayName), [displayName])

  useEffect(() => {
    if (!open) return

    const onPointerDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false)
    }

    document.addEventListener("mousedown", onPointerDown)
    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("mousedown", onPointerDown)
      document.removeEventListener("keydown", onKeyDown)
    }
  }, [open])

  return (
    <div ref={rootRef} className="relative p-2.5">
      <AnimatePresence>
        {open && signedIn ? (
          <motion.div
            id={menuId}
            role="menu"
            aria-label="Account menu"
            initial={{ opacity: 0, y: 6, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 6, scale: 0.98 }}
            transition={{ duration: 0.14 }}
            className="absolute bottom-[calc(100%-0.125rem)] left-2.5 right-2.5 z-20 overflow-hidden rounded-xl border border-[#E2E8F0] bg-white shadow-[0_14px_34px_-12px_rgba(23,37,84,0.18)]"
          >
            {!isGuest ? (
              <>
                <MenuItem
                  icon={<Pencil className="size-4" />}
                  label="Edit profile"
                  onClick={() => {
                    setOpen(false)
                    onOpenProfile()
                  }}
                />
                <div className="h-px bg-[#F1F5F9]" />
              </>
            ) : null}
            <MenuItem
              icon={<LogOut className="size-4" />}
              label="Sign out"
              danger
              onClick={() => {
                setOpen(false)
                void signOut({ callbackUrl: "/login" })
              }}
            />
          </motion.div>
        ) : null}
      </AnimatePresence>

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
        className="flex w-full items-center gap-2.5 rounded-xl px-2 py-1.5 text-left transition-colors hover:bg-[#F7F9FC]"
      >
        <span className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-[#172554] to-[#2563EB] text-[11px] font-bold tracking-wide text-white shadow-2xs">
          {initials}
        </span>
        <span className="min-w-0 flex-1">
          <span
            suppressHydrationWarning
            className="flex items-center gap-1.5 truncate text-[13px] font-semibold text-[#172554]"
          >
            <span className="truncate">{displayName}</span>
            {role ? (
              <span className="inline-flex shrink-0 items-center rounded-md bg-[#EFF6FF] px-1.5 py-0.5 text-[10px] font-semibold capitalize text-[#1D4ED8] ring-1 ring-blue-200/70">
                {role.replace("faculty_", "").replace("dean_", "dean ")}
              </span>
            ) : null}
          </span>
          <span suppressHydrationWarning className="block truncate text-[11px] text-[#64748B]">
            {department ? `${department} · ` : ""}
            {displayEmail}
          </span>
        </span>
        {signedIn ? (
          <ChevronUp
            className={cn(
              "size-4 shrink-0 text-[#94A3B8] transition-transform",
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
        "flex w-full items-center gap-2.5 px-3.5 py-2.5 text-left text-[13px] font-medium transition-colors",
        danger
          ? "text-[#DC2626] hover:bg-red-50"
          : "text-[#1E293B] hover:bg-[#F7F9FC] hover:text-[#172554]",
      )}
    >
      <span className={cn("shrink-0", danger ? "text-[#DC2626]" : "text-[#64748B]")}>{icon}</span>
      {label}
    </button>
  )
}
