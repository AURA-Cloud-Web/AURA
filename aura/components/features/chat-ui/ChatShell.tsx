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
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [desktopSidebarOpen, setDesktopSidebarOpen] = useState(true)
  const [profileOpen, setProfileOpen] = useState(false)
  const [bugReportOpen, setBugReportOpen] = useState(false)
  const [isOffline, setIsOffline] = useState(false)
  const [offlineReady, setOfflineReady] = useState(false)

  useEffect(() => {
    const goOnline = () => setIsOffline(false)
    const goOffline = () => setIsOffline(true)
    setOfflineReady(true)
    setIsOffline(!navigator.onLine)
    window.addEventListener("online", goOnline)
    window.addEventListener("offline", goOffline)
    return () => {
      window.removeEventListener("online", goOnline)
      window.removeEventListener("offline", goOffline)
    }
  }, [])

  useEffect(() => {
    if (!chat.hasHydrated || promptHandled.current) return
    const prompt = searchParams.get("prompt")?.trim()
    if (!prompt) return
    promptHandled.current = true
    queueMicrotask(() => {
      router.replace("/", { scroll: false })
    })
    void chat.handleSendMessage(prompt)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one-shot handoff
  }, [searchParams, router, chat.hasHydrated])

  useEffect(() => {
    const stored = localStorage.getItem("aura-sidebar-open")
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
  const activeThreadTitle = chat.threads.find((t) => t.id === chat.activeThreadId)?.title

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
      <div className="flex h-[100dvh] overflow-hidden bg-white text-[#0b1b3b]">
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

        <main id="main-content" className="relative flex min-w-0 flex-1 flex-col bg-white">
          <div className="pointer-events-none absolute inset-0 overflow-hidden">
            <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(37,99,235,0.045),transparent_58%),radial-gradient(ellipse_at_bottom_right,rgba(147,197,253,0.06),transparent_55%)]" />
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
              activeThreadTitle={hasMessages ? activeThreadTitle : undefined}
            />

            {offlineReady && isOffline ? (
              <div className="flex items-center justify-center gap-2 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs font-medium text-amber-800">
                <span className="size-2 animate-pulse rounded-full bg-amber-500" />
                <WifiOff className="size-3.5" />
                You&apos;re offline. Messages will fail until you reconnect.
              </div>
            ) : null}

            {chat.errorMessage ? (
              <div
                role="alert"
                className="flex items-center justify-center gap-3 border-b border-red-200 bg-red-50 px-4 py-2 text-xs font-medium text-red-700"
              >
                <span className="min-w-0 text-center">{chat.errorMessage}</span>
                <button
                  type="button"
                  onClick={() => chat.setErrorMessage(null)}
                  aria-label="Dismiss error"
                  className="shrink-0 rounded-md px-2 py-0.5 text-[11px] font-semibold text-red-700 transition-colors hover:bg-red-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400/50"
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

            <div className="shrink-0">{composer}</div>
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
