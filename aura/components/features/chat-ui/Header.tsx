"use client"

import React, { useState } from "react"
import Link from "next/link"
import { ConfirmChatRemoval } from "@/components/ui/dialog"
import {
  Download,
  LayoutDashboard,
  LogIn,
  Menu,
  Landmark,
  PanelLeftOpen,
  Trash2,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { useSession } from "next-auth/react"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"

interface HeaderProps {
  onToggleSidebar: () => void
  onToggleDesktopSidebar: () => void
  desktopSidebarOpen: boolean
  onClearChat: () => void
  canInstall: boolean
  onInstall: () => void
  hasMessages?: boolean
  activeThreadTitle?: string
}

export function Header({
  onToggleSidebar,
  onToggleDesktopSidebar,
  desktopSidebarOpen,
  onClearChat,
  canInstall,
  onInstall,
  hasMessages,
  activeThreadTitle,
}: HeaderProps) {
  const { data: session } = useSession()
  const [confirmClear, setConfirmClear] = useState(false)
  const isSignedInMember = Boolean(session?.user && session.user.role !== "guest")

  return (
    <header className="relative z-30 h-16 shrink-0 border-b border-aura-border bg-background">
      {confirmClear && (
        <ConfirmChatRemoval clear title={activeThreadTitle || "this conversation"}
          onClose={() => setConfirmClear(false)} onConfirm={onClearChat} />
      )}
      <div className="flex h-full items-center justify-between gap-1 px-2 sm:gap-3 sm:px-3 lg:px-5">
        <div className="flex min-w-0 items-center gap-1 sm:gap-2.5">
          {/* Mobile drawer trigger */}
          <button
            type="button"
            onClick={onToggleSidebar}
            aria-label="Open menu"
            className="rounded-lg p-2.5 text-quiet transition-colors hover:bg-muted hover:text-aura-navy active:scale-95 lg:hidden"
          >
            <Menu className="size-5" />
          </button>

          {/* Desktop reopen sidebar trigger (only when collapsed) */}
          <button
            type="button"
            onClick={onToggleDesktopSidebar}
            aria-label="Show sidebar"
            title="Show sidebar"
            className={cn(
              "rounded-lg p-1.5 text-quiet transition-colors hover:bg-muted hover:text-aura-navy active:scale-95",
              desktopSidebarOpen ? "hidden" : "hidden lg:inline-flex",
            )}
          >
            <PanelLeftOpen className="size-4" />
          </button>

          {/* Show brand only on mobile or when the desktop sidebar is collapsed */}
          <div
            className={cn(
              "flex items-center gap-2",
              desktopSidebarOpen ? "lg:hidden" : "flex",
            )}
          >
            <BrandMark className="size-7" />
            <span className="text-[15px] font-bold tracking-tight text-aura-navy">AURA</span>
          </div>

          <div className="hidden min-w-0 items-center gap-2 text-sm font-medium text-aura-slate lg:flex">
            {hasMessages ? (
              <h1 className="truncate text-aura-navy">{activeThreadTitle || "Conversation"}</h1>
            ) : (
              <><Landmark className="size-4 text-accent-foreground" /> Dhirubhai Ambani University</>
            )}
          </div>
          {hasMessages && <h1 className="sr-only lg:hidden">{activeThreadTitle || "Conversation"}</h1>}
        </div>

        <div className="flex shrink-0 items-center gap-0.5 sm:gap-1.5">
          <ThemeToggle />
          {isSignedInMember ? (
            <Link
              href="/dashboard"
              aria-label="Open Dashboard"
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-aura-surface-subtle px-2.5 py-1.5 text-xs font-semibold text-aura-cobalt-hover transition-colors hover:border-hover-line hover:bg-accent lg:hidden"
            >
              <LayoutDashboard className="size-3.5" />
              <span className="hidden sm:inline">Dashboard</span>
            </Link>
          ) : null}
          {canInstall ? (
            <IconButton label="Install app" onClick={onInstall}>
              <Download className="size-4" />
            </IconButton>
          ) : null}
          {hasMessages && (
            <button type="button" onClick={() => setConfirmClear(true)}
              aria-label="Clear chat" title="Clear chat"
              className="inline-flex min-h-10 items-center gap-2 rounded-lg px-3 text-sm font-medium text-aura-slate hover:bg-red-50 hover:text-destructive">
              <Trash2 className="size-4" />
              <span className="hidden sm:inline">Clear</span>
            </button>
          )}
          {!isSignedInMember && (
            <Link href="/login" className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-primary px-3 sm:px-4 text-sm font-semibold text-primary-foreground hover:bg-action-hover">
              <LogIn className="hidden size-4 sm:block" /> Sign in
            </Link>
          )}
        </div>
      </div>
    </header>
  )
}

interface IconButtonProps {
  label: string
  onClick: () => void
  children: React.ReactNode
}

function IconButton({ label, onClick, children }: IconButtonProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className="rounded-lg p-1.5 text-quiet transition-colors hover:bg-muted hover:text-aura-navy"
    >
      {children}
    </button>
  )
}
