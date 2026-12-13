"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { WifiOff } from "lucide-react"
import { useAuraChat } from "@/hooks/use-aura-chat"
import type { CalendarPlanDecision } from "@/lib/chat-types"
import { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { usePWAInstall } from "@/hooks/use-pwa-install"
import { DocumentViewerProvider } from "@/hooks/use-document-viewer"
import { Sidebar } from "./Sidebar"
import { Header } from "./Header"
import { MessageList } from "./MessageList"
import { Composer } from "./Composer"
import { EmptyState } from "./EmptyState"
import { ProfileModal } from "./ProfileModal"
import { BugReportModal } from "./BugReportModal"
import { DocumentViewerSheet } from "./DocumentViewerSheet"
import { useSession } from "next-auth/react"
import { InstallPromptBanner } from "./InstallPromptBanner"
import { AuroraBackground } from "@/components/ui/aurora-background"

export function ChatShell() {
  const chat = useAuraChat()
  const { canInstall, promptInstall, showInstallUi } = usePWAInstall()
  const router = useRouter()
  const searchParams = useSearchParams()
  const { data: session } = useSession()
  const sessionRole = (session?.user?.role as string) || ""
  const isFacultyUser =
    sessionRole.startsWith("faculty") || sessionRole.startsWith("dean") || sessionRole === "registrar"
  const calendarSync = useGoogleCalendarSync({
    enabled: chat.hasHydrated && Boolean(session?.user && session.user.role !== "guest"),
    requireTimetableSyncScope: !isFacultyUser,
  })
  const promptHandled = useRef(false)
  const greetingDone = useRef(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  // Desktop sidebar visibility. Default open for SSR/first paint; hydrate the
  // persisted preference after mount to avoid a hydration mismatch.
  const [desktopSidebarOpen, setDesktopSidebarOpen] = useState(true)
  const [profileOpen, setProfileOpen] = useState(false)
  const [bugReportOpen, setBugReportOpen] = useState(false)
  // Always false for SSR + first client paint; only show after mount to avoid hydration mismatch.
  const [isOffline, setIsOffline] = useState(false)
  const [offlineReady, setOfflineReady] = useState(false)

  useEffect(() => {
    const goOnline = () => setIsOffline(false)
    const goOffline = () => setIsOffline(true)
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOfflineReady(true)
    setIsOffline(!navigator.onLine)
    window.addEventListener("online", goOnline)
    window.addEventListener("offline", goOffline)
    return () => {
      window.removeEventListener("online", goOnline)
      window.removeEventListener("offline", goOffline)
    }
  }, [])

  // Consume ?prompt= from dashboard quick actions once, then clear the URL.
  useEffect(() => {
    if (!chat.hasHydrated || promptHandled.current) return
    const prompt = searchParams.get("prompt")?.trim()
    if (!prompt) return
    promptHandled.current = true
    // Defer navigation until the router is ready (avoids "Router action before initialization").
    queueMicrotask(() => {
      router.replace("/", { scroll: false })
    })
    void chat.handleSendMessage(prompt)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one-shot handoff
  }, [searchParams, router, chat.hasHydrated])

  useEffect(() => {
    if (!chat.hasHydrated) return
    if (
      !greetingDone.current &&
      session?.user &&
      session.user.role !== "guest" &&
      !session.user.fullName &&
      !chat.studentProfile.name &&
      !searchParams.get("prompt")
    ) {
      greetingDone.current = true
      chat.insertGreeting(
        "Welcome to DAU! I noticed you haven't set your preferred name yet. What would you like me to call you?"
      )
    }
  }, [chat.hasHydrated, chat.studentProfile.name, session, chat, searchParams])

  useEffect(() => {
    const stored = localStorage.getItem("aura-sidebar-open")
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (stored !== null) setDesktopSidebarOpen(stored === "1")
  }, [])

  const toggleDesktopSidebar = useCallback(() => {
    setDesktopSidebarOpen((prev) => {
      const next = !prev
      try {
        localStorage.setItem("aura-sidebar-open", next ? "1" : "0")
      } catch {
        /* storage unavailable */
      }
      return next
    })
  }, [])

  const regenerate = chat.handleRegenerate
  const sendMessage = chat.handleSendMessage
  const handleRegenerate = useCallback(() => {
    void regenerate()
  }, [regenerate])

  const handleCalendarSyncConfirm = useCallback(() => {
    void sendMessage("confirm")
  }, [sendMessage])

  const handleCalendarPlanDecision = useCallback(
    (decision: CalendarPlanDecision) => {
      const text =
        decision.decision === "confirm"
          ? "Confirm calendar plan"
          : decision.decision === "approve"
            ? "Approve calendar plan"
            : decision.decision === "reject"
              ? "Reject calendar plan"
              : decision.decision === "cancel"
                ? "Cancel calendar plan"
                : decision.decision === "reschedule"
                  ? decision.reason?.trim() || decision.note?.trim() || "Reschedule booking"
                  : decision.decision === "alternatives"
                    ? decision.slotIndex !== undefined
                      ? `Select alternative slot ${decision.slotIndex + 1}`
                      : "Show alternative slots"
                    : decision.note?.trim() || "Modify calendar plan"
      void sendMessage(text, { calendarAction: decision })
    },
    [sendMessage],
  )

  const handleBookingPrompt = useCallback(
    (text: string) => {
      void sendMessage(text)
    },
    [sendMessage],
  )

  const hasMessages = chat.messages.length > 0

  const composer = (
    <Composer
      inputText={chat.inputText}
      setInputText={chat.setInputText}
      loading={chat.loading}
      isRecording={chat.isRecording}
      isTranscribing={chat.isTranscribing}
      recordingVolume={chat.recordingVolume}
      onSend={chat.handleSendMessage}
      onMicClick={chat.handleMicClick}
      onStop={chat.stopGeneration}
      remainingQuota={chat.remainingQuota}
      quotaHasOwnKey={chat.quotaHasOwnKey}
      campusPulseEnabled={chat.campusPulseEnabled}
      variant={hasMessages ? "docked" : "centered"}
    />
  )

  return (
    <DocumentViewerProvider key={chat.storageScope ?? "pending-session"}>
      <div className="flex h-[100dvh] overflow-hidden bg-theme-black text-neutral-100">
        <Sidebar
          threads={chat.threads}
          activeThreadId={chat.activeThreadId}
          onSelectThread={chat.setActiveThreadId}
          onNewChat={chat.startNewChat}
          onDeleteThread={chat.deleteThread}
          onOpenProfile={() => setProfileOpen(true)}
          onOpenBugReport={() => setBugReportOpen(true)}
          studentProfile={chat.studentProfile}
          mobileOpen={sidebarOpen}
          onCloseMobile={() => setSidebarOpen(false)}
          collapsed={!desktopSidebarOpen}
          onCollapse={toggleDesktopSidebar}
        />

        <main className="relative flex min-w-0 flex-1 flex-col">
          <div className="pointer-events-none absolute inset-0 overflow-hidden">
            <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(244,80,59,0.06),transparent_55%),radial-gradient(ellipse_at_bottom_right,rgba(255,190,63,0.05),transparent_50%)]" />
          </div>

          <div className="relative z-10 flex h-full flex-col">
            <Header
              onToggleSidebar={() => setSidebarOpen(true)}
              onToggleDesktopSidebar={toggleDesktopSidebar}
              desktopSidebarOpen={desktopSidebarOpen}
              onClearChat={chat.handleClearChat}
              canInstall={canInstall}
              onInstall={() => {
                void promptInstall()
              }}
            />

            {offlineReady && isOffline ? (
              <div className="flex items-center justify-center gap-2 border-b border-theme-yellow/20 bg-theme-yellow/10 px-4 py-2 text-xs text-theme-yellow">
                <span className="size-2 animate-pulse rounded-full bg-theme-yellow" />
                <WifiOff className="size-3.5" />
                You&apos;re offline. Messages will fail until you reconnect.
              </div>
            ) : null}

            {chat.errorMessage ? (
              <div
                role="alert"
                className="flex items-center justify-center gap-3 border-b border-theme-red/20 bg-theme-red/10 px-4 py-2 text-xs text-theme-red"
              >
                <span className="min-w-0 text-center">{chat.errorMessage}</span>
                <button
                  type="button"
                  onClick={() => chat.setErrorMessage(null)}
                  aria-label="Dismiss error"
                  className="shrink-0 rounded-md px-1.5 py-0.5 text-[11px] font-medium text-theme-red/80 transition-colors hover:bg-theme-red/15 hover:text-theme-red focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-theme-red/40"
                >
                  Dismiss
                </button>
              </div>
            ) : null}

            {hasMessages ? (
              <div className="flex-1 overflow-y-auto chat-v2-scroll">
                <MessageList
                  calendarSync={calendarSync}
                  messages={chat.messages}
                  loading={chat.loading}
                  thinkingStep={chat.thinkingStep}
                  activeCitations={chat.activeCitations}
                  onRegenerate={handleRegenerate}
                  onCalendarSyncConfirm={handleCalendarSyncConfirm}
                  onCalendarPlanDecision={handleCalendarPlanDecision}
                  onBookingPrompt={handleBookingPrompt}
                  continuation={chat.activeThreadIsContinuation}
                />
              </div>
            ) : (
              <div className="min-h-0 flex-1 overflow-y-auto chat-v2-scroll">
                <AuroraBackground className="flex min-h-full items-center justify-center py-2">
                  <EmptyState
                    onSelectPrompt={chat.handleSendMessage}
                    userName={chat.studentProfile.name}
                    disabled={chat.loading}
                  />
                </AuroraBackground>
              </div>
            )}
            {/*
              The composer renders exactly once, in this single stable tree
              position, regardless of `hasMessages`. It previously lived
              nested inside <EmptyState> while empty and as a bare sibling
              once messages existed — two different places in the tree — so
              React unmounted and remounted the underlying <textarea> the
              instant the first message was sent. On mobile that mid-typing
              remount is what caused the software keyboard to flicker and the
              caret/cursor to jump or vanish. Only the `variant` prop (visual
              styling) changes now; the DOM node itself never gets recreated.
            */}
            <div className="shrink-0">{composer}</div>
            {/* Reserve space so the install banner does not cover the composer. */}
            {showInstallUi ? <div className="h-24 shrink-0 sm:h-28" aria-hidden /> : null}
          </div>
        </main>

        <ProfileModal
          open={profileOpen}
          onClose={() => setProfileOpen(false)}
          profile={chat.studentProfile}
          onSave={chat.saveProfile}
        />

        <BugReportModal
          open={bugReportOpen}
          onClose={() => setBugReportOpen(false)}
        />

        <DocumentViewerSheet />
        <InstallPromptBanner />
      </div>
    </DocumentViewerProvider>
  )
}
