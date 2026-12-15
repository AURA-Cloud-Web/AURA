"use client"

import React, { useEffect, useRef, useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import {
  Download,
  LayoutDashboard,
  LogIn,
  Menu,
  MessageSquare,
  PanelLeftOpen,
  Trash2,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { useSession } from "next-auth/react"
import { BrandMark } from "@/components/ui/brand-mark"

interface HeaderProps {
  onToggleSidebar: () => void
  onToggleDesktopSidebar: () => void
  desktopSidebarOpen: boolean
  onClearChat: () => void
  canInstall: boolean
  onInstall: () => void
  activeThreadTitle?: string
}

export function Header({
  onToggleSidebar,
  onToggleDesktopSidebar,
  desktopSidebarOpen,
  onClearChat,
  canInstall,
  onInstall,
  activeThreadTitle,
}: HeaderProps) {
  const router = useRouter()
  const { data: session } = useSession()
  const [confirmClear, setConfirmClear] = useState(false)
  const confirmTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const isSignedInMember = Boolean(session?.user && session.user.role !== "guest")

  useEffect(() => {
    return () => {
      if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current)
    }
  }, [])

  const handleClear = () => {
    if (confirmTimerRef.current) {
      clearTimeout(confirmTimerRef.current)
      confirmTimerRef.current = null
    }
    if (confirmClear) {
      onClearChat()
      setConfirmClear(false)
    } else {
      setConfirmClear(true)
      confirmTimerRef.current = setTimeout(() => setConfirmClear(false), 3000)
    }
  }

  return (
    <header className="sticky top-0 z-30 h-14 border-b border-[#E2E8F0] bg-white/90 backdrop-blur-md">
      <div className="flex h-full items-center justify-between gap-3 px-3 md:px-5">
        <div className="flex min-w-0 items-center gap-2.5">
          {/* Mobile drawer trigger */}
          <button
            type="button"
            onClick={onToggleSidebar}
            aria-label="Open menu"
            className="rounded-lg p-1.5 text-[#64748B] transition-colors hover:bg-[#F1F5F9] hover:text-[#172554] active:scale-95 md:hidden"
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
              "rounded-lg p-1.5 text-[#64748B] transition-colors hover:bg-[#F1F5F9] hover:text-[#172554] active:scale-95",
              desktopSidebarOpen ? "hidden" : "hidden md:inline-flex",
            )}
          >
            <PanelLeftOpen className="size-4" />
          </button>

          {/* Show brand only on mobile or when the desktop sidebar is collapsed */}
          <div
            className={cn(
              "flex items-center gap-2",
              desktopSidebarOpen ? "md:hidden" : "flex",
            )}
          >
            <BrandMark className="size-7" />
            <span className="text-[15px] font-bold tracking-tight text-[#172554]">AURA</span>
          </div>

          {/* Active conversation context (no duplicate AURA label when sidebar is open) */}
          {activeThreadTitle ? (
            <div className="flex min-w-0 items-center gap-2">
              {!desktopSidebarOpen ? (
                <span className="hidden h-4 w-px bg-[#E2E8F0] md:inline-block" aria-hidden="true" />
              ) : null}
              <span className="hidden size-6 shrink-0 items-center justify-center rounded-lg bg-[#EFF6FF] text-[#2563EB] md:inline-flex">
                <MessageSquare className="size-3.5" />
              </span>
              <h1 className="hidden max-w-[360px] truncate text-sm font-semibold tracking-tight text-[#172554] md:block lg:max-w-[480px]">
                {activeThreadTitle}
              </h1>
            </div>
          ) : (
            <div className="hidden items-center gap-2 md:flex">
              {!desktopSidebarOpen ? (
                <span className="h-4 w-px bg-[#E2E8F0]" aria-hidden="true" />
              ) : null}
              <span className="inline-flex items-center gap-1.5 rounded-full border border-[#E2E8F0] bg-[#F7F9FC] px-2.5 py-0.5 text-[11px] font-medium text-[#64748B]">
                <span className="size-1.5 rounded-full bg-[#059669]" />
                DAU Campus Assistant
              </span>
            </div>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {isSignedInMember ? (
            <Link
              href="/dashboard"
              aria-label="Open Dashboard"
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F7F9FC] px-2.5 py-1.5 text-xs font-semibold text-[#1D4ED8] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] md:hidden"
            >
              <LayoutDashboard className="size-3.5" />
              <span>Dashboard</span>
            </Link>
          ) : null}
          {canInstall ? (
            <IconButton label="Install app" onClick={onInstall}>
              <Download className="size-4" />
            </IconButton>
          ) : null}
          <button
            type="button"
            onClick={handleClear}
            aria-label={confirmClear ? "Confirm clear chat" : "Clear chat"}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-all active:scale-[0.98]",
              confirmClear
                ? "border-red-600 bg-red-600 text-white shadow-xs"
                : "border-transparent text-[#64748B] hover:border-[#E2E8F0] hover:bg-[#F7F9FC] hover:text-[#172554]",
            )}
          >
            <Trash2 className="size-3.5" />
            <span className="hidden sm:inline">
              {confirmClear ? "Confirm clear" : "Clear"}
            </span>
          </button>
          {!isSignedInMember ? (
            <button
              type="button"
              aria-label="Sign in"
              onClick={() => router.push("/login")}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-[#1D4ED8]"
            >
              <LogIn className="size-3.5" />
              <span className="hidden sm:inline">Sign in</span>
            </button>
          ) : null}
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
      className="rounded-lg p-1.5 text-[#64748B] transition-colors hover:bg-[#F1F5F9] hover:text-[#172554]"
    >
      {children}
    </button>
  )
}
