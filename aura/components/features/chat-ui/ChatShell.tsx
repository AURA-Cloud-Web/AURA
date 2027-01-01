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
import { GuestWelcome } from "./GuestWelcome"
import { MessageList } from "./MessageList"
import { Composer } from "./Composer"
import { MobileNav } from "@/components/ui/mobile-nav"
import { navAccess, navItems } from "@/lib/workspace-nav"
import { EmptyState } from "./EmptyState"
import { DocumentViewerSheet } from "./DocumentViewerSheet"
import { useSession } from "next-auth/react"
import { draftKey, useDraft } from "@/lib/draft"
import { InstallPromptBanner } from "./InstallPromptBanner"
import dynamic from "next/dynamic"

const ProfileModal = dynamic(() => import("./ProfileModal").then(m => m.ProfileModal))
const DeleteChatsDialog = dynamic(() => import("./DeleteChatsDialog").then(m => m.DeleteChatsDialog))
const BugReportModal = dynamic(() => import("./BugReportModal").then(m => m.BugReportModal))

export function ChatShell() {
  const chat = useAuraChat()
  const { canInstall, promptInstall } = usePWAInstall()
  const router = useRouter()
  const searchParams = useSearchParams()
  const { data: session, status: sessionStatus } = useSession()
  const isMember = Boolean(session?.user && session.user.role !== "guest")
  const sessionRole = (session?.user?.role as string) || ""
  const isFacultyUser =
    sessionRole.startsWith("faculty") || sessionRole.startsWith("dean") || sessionRole === "registrar"
  const calendarSync = useGoogleCalendarSync({
    enabled: chat.hasHydrated && isMember,
    requireTimetableSyncScope: !isFacultyUser,
  })
  // A question someone was still writing survives a reload or a closed tab.
  useDraft(chat.hasHydrated && chat.storageScope ? draftKey(chat.storageScope, "question") : null, chat.inputText, chat.setInputText)
  const promptHandled = useRef(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [desktopSidebarOpen, setDesktopSidebarOpen] = useState(true)
  const [profileOpen, setProfileOpen] = useState(false)
  const [deleteAllOpen, setDeleteAllOpen] = useState(false)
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
    chat.setInputText(prompt)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one-shot handoff
  }, [searchParams, router, chat.hasHydrated])

  // The open chat has its own address, /?chat=<id>, which works for whoever has that chat.
  // Read from the address bar, because searchParams lags behind replaceState by a render.
  const linkedChat = useRef<string | null>(null)
  const chatBeforeLink = useRef<string | null | undefined>(undefined)
  const { hasHydrated, activeThreadId, threads, setActiveThreadId, startNewChat } = chat
  useEffect(() => {
    const address = new URLSearchParams(window.location.search)
    if (!hasHydrated || address.get("prompt")) return
    const asked = address.get("chat")
    if (asked && asked !== linkedChat.current) {
      if (asked === "new") {
        window.history.replaceState(null, "", "/")
        startNewChat()
        return
      }
      if (threads.some((thread) => thread.id === asked)) {
        linkedChat.current = asked
        if (asked !== activeThreadId) setActiveThreadId(asked)
        return
      }
      // It may still be on its way from the server. Moving to another chat ends the wait.
      if (chatBeforeLink.current === undefined) chatBeforeLink.current = activeThreadId
      if (chatBeforeLink.current === activeThreadId) return
    }
    chatBeforeLink.current = undefined
    linkedChat.current = activeThreadId
    if (asked !== activeThreadId) {
      window.history.replaceState(null, "", activeThreadId ? `/?chat=${encodeURIComponent(activeThreadId)}` : "/")
    }
  }, [searchParams, hasHydrated, activeThreadId, threads, setActiveThreadId, startNewChat])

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
      unavailable={!chat.hasHydrated || isOffline}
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
      <div className="flex h-[100dvh] overflow-hidden bg-background text-foreground">
        <Sidebar
          threads={chat.threads}
          activeThreadId={chat.activeThreadId}
          onSelectThread={chat.setActiveThreadId}
          onNewChat={chat.startNewChat}
          onDeleteThread={chat.deleteThread}
          onDeleteAll={() => setDeleteAllOpen(true)}
          onOpenProfile={() => setProfileOpen(true)}
          onOpenBugReport={() => setBugReportOpen(true)}
          studentProfile={chat.studentProfile}
          mobileOpen={sidebarOpen}
          onCloseMobile={() => setSidebarOpen(false)}
          collapsed={!desktopSidebarOpen}
          onCollapse={toggleDesktopSidebar}
        />

        <main id="main-content" className="relative flex min-w-0 flex-1 flex-col bg-background">
          <div className="relative flex h-full min-h-0 flex-col">
            <Header
              key={`header-${chat.activeThreadId}`}
              hasMessages={hasMessages}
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
                You’re offline. You can keep writing until you reconnect.
              </div>
            ) : null}

            {chat.errorMessage ? (
              <div
                role="alert"
                className="flex items-center justify-center gap-3 border-b border-red-200 bg-red-50 px-4 py-2 text-xs font-medium text-destructive"
              >
                <span className="min-w-0 text-center">{chat.errorMessage}</span>
                <button
                  type="button"
                  onClick={() => chat.setErrorMessage(null)}
                  aria-label="Dismiss error"
                  className="shrink-0 rounded-md px-2 py-0.5 text-2xs font-semibold text-destructive transition-colors hover:bg-red-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400/50"
                >
                  Dismiss
                </button>
              </div>
            ) : null}

            {hasMessages ? (
              <div key={`log-${chat.activeThreadId}`} className="min-h-0 flex-1 overflow-y-auto chat-v2-scroll">
                <MessageList
                  threadId={chat.activeThreadId}
                  calendarSync={calendarSync}
                  messages={chat.messages}
                  loading={chat.loading}
                  thinkingStep={chat.thinkingStep}
                  activeCitations={chat.activeCitations}
                  onRegenerate={handleRegenerate}
                  onCalendarSyncConfirm={handleCalendarSyncConfirm}
                  onCalendarCancel={chat.cancelCalendarAction}
                  onCalendarPlanDecision={handleCalendarPlanDecision}
                  onBookingPrompt={handleBookingPrompt}
                  continuation={chat.activeThreadIsContinuation}
                />
              </div>
            ) : (
              <div className="min-h-0 flex-1 overflow-y-auto chat-v2-scroll">
                <EmptyState
                  composer={composer}
                  onSelectPrompt={chat.handleSendMessage}
                  userName={chat.studentProfile.name}
                  disabled={!chat.hasHydrated || chat.loading || chat.isRecording || chat.isTranscribing || isOffline}
                />
              </div>
            )}

            {hasMessages && composer}
            <InstallPromptBanner inline />
            {isMember ? (
              <MobileNav items={navItems("/", navAccess(session?.user))} className="shrink-0" />
            ) : sessionStatus === "loading" ? (
              // Holds the bar's place, so the page doesn't jump when the session arrives.
              <div className="h-16 shrink-0 border-t border-border bg-card/95 lg:hidden" />
            ) : null}
          </div>
        </main>

        {profileOpen && <ProfileModal
          open={profileOpen}
          onClose={() => setProfileOpen(false)}
          profile={chat.studentProfile}
          onSave={chat.saveProfile}
        />}

        {deleteAllOpen && <DeleteChatsDialog
          onAccount={isMember}
          onDelete={chat.deleteAllThreads}
          onClose={() => setDeleteAllOpen(false)}
        />}

        {bugReportOpen && <BugReportModal
          open={bugReportOpen}
          onClose={() => setBugReportOpen(false)}
        />}

        {hasHydrated && sessionStatus === "authenticated" && sessionRole === "guest" && !session?.user?.twoFactorPending
          ? <GuestWelcome />
          : null}
        <DocumentViewerSheet />
      </div>
    </DocumentViewerProvider>
  )
}
