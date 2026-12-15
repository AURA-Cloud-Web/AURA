"use client"

import Link from "next/link"
import { useEffect } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import {
  ArrowLeft,
  CalendarCheck2,
  CalendarX2,
  CheckCircle2,
  Loader2,
  RefreshCw,
  Unlink,
  AlertTriangle,
} from "lucide-react"
import { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { SchedulingPreferencesPanel } from "@/components/features/settings/SchedulingPreferencesPanel"
import { FacultyAvailabilityPanel } from "@/components/features/settings/FacultyAvailabilityPanel"
import { FacultyCalendarConnectCard } from "@/components/features/settings/FacultyCalendarConnectCard"
import { WorkspaceShell } from "@/components/ui/workspace-shell"

export default function CalendarSettingsPage() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const role = (session?.user?.role as string) || ""
  const isGuest = role === "guest"
  const isStudent = role === "student"
  const isFaculty = role.startsWith("faculty") || role.startsWith("dean") || role === "registrar"
  const canUseCalendarSettings = isStudent || isFaculty
  const {
    status: calStatus,
    syncPhase,
    lastSync,
    error,
    canWriteCalendar,
    connect,
    sync,
    disconnect,
  } = useGoogleCalendarSync({
    enabled: status === "authenticated" && canUseCalendarSettings,
    requireTimetableSyncScope: isStudent,
  })

  useEffect(() => {
    if (status === "unauthenticated" || isGuest) {
      router.push("/login")
    }
  }, [status, isGuest, router])

  if (status === "loading" || status === "unauthenticated" || isGuest) {
    return (
      <div className="flex h-[100dvh] items-center justify-center bg-[#F7F9FC]">
        <Loader2 className="size-7 animate-spin text-[#2563EB]" />
      </div>
    )
  }

  if (!canUseCalendarSettings) {
    return (
      <div className="flex min-h-[100dvh] flex-col items-center justify-center bg-[#F7F9FC] p-6 text-[#1E293B]">
        <div className="w-full max-w-md rounded-2xl border border-[#E2E8F0] bg-white p-6 text-center shadow-sm">
          <AlertTriangle className="mx-auto mb-4 size-10 text-[#D97706]" />
          <h1 className="mb-2 text-lg font-bold text-[#172554]">Students &amp; Faculty Only</h1>
          <p className="mb-6 text-sm text-[#64748B]">
            Google Calendar settings are available for student and faculty accounts.
          </p>
          <Link
            href="/"
            className="inline-flex items-center gap-2 rounded-xl bg-[#2563EB] px-4 py-2 text-sm font-semibold text-white hover:bg-[#1D4ED8]"
          >
            <ArrowLeft className="size-4" /> Back to Chat
          </Link>
        </div>
      </div>
    )
  }

  const isLoading = calStatus === "loading"
  const isSyncing = calStatus === "syncing"
  const isConnected = calStatus === "connected"
  const isNotConnected = calStatus === "not_connected"

  return (
    <WorkspaceShell
      section="settings"
      activeHref="/settings/calendar"
      title={isFaculty ? "Faculty Calendar & Office Hours" : "Google Calendar & Scheduling"}
      subtitle={
        isFaculty
          ? "Manage Google Calendar availability permissions, publish office hours, and configure student appointment policies."
          : "Sync your timetable, configure study rules, and choose how AURA automates your schedule."
      }
      badge="Calendar"
      showCalendarSettings={true}
      contentClassName="max-w-6xl space-y-4"
    >
      {error && (
        <div className="flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs leading-relaxed text-[#DC2626]">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[#DC2626]" />
          <span>{error}</span>
        </div>
      )}

      {calStatus === "unavailable" && (
        <p className="rounded-xl border border-[#E2E8F0] bg-white p-4 text-sm text-[#64748B]">
          Google Calendar sync is not available yet.
        </p>
      )}

      {isLoading && (
        <div className="flex items-center justify-center rounded-2xl border border-[#E2E8F0] bg-white px-5 py-4 shadow-[0_1px_2px_rgba(23,37,84,0.04)]">
          <Loader2 className="size-4 animate-spin text-[#2563EB]" />
          <span className="ml-2.5 text-xs font-medium text-[#64748B]">Checking Google Calendar connection…</span>
        </div>
      )}

      {isFaculty && !isLoading && calStatus !== "unavailable" && (
        <FacultyCalendarConnectCard
          status={calStatus}
          email={session?.user?.email}
          canWriteCalendar={canWriteCalendar}
          onConnect={connect}
          onDisconnect={disconnect}
        />
      )}

      {isStudent && isNotConnected && (
        <div className="flex flex-col gap-4 rounded-2xl border border-[#E2E8F0] bg-white p-4 shadow-[0_1px_3px_rgba(23,37,84,0.04)] sm:flex-row sm:items-center sm:justify-between sm:px-5">
          <div className="flex items-start gap-3">
            <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-[#F1F5F9] text-[#64748B] ring-1 ring-[#E2E8F0]">
              <CalendarX2 className="size-5" />
            </div>
            <div>
              <p className="text-sm font-semibold text-[#172554]">Google Calendar Not Connected</p>
              <p className="mt-0.5 text-xs text-[#64748B]">
                Link your DAU Google account to sync weekly classes, rooms, and automatic phone reminders.
              </p>
            </div>
          </div>

          <button
            id="google-calendar-connect-btn"
            type="button"
            onClick={() => void connect({ returnTo: "/settings/calendar" })}
            className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-gradient-to-b from-[#2563EB] to-[#1D4ED8] px-4 py-2.5 text-xs font-semibold text-white shadow-xs transition-all hover:brightness-105"
          >
            <CalendarCheck2 className="size-4" />
            Connect Google Calendar
          </button>
        </div>
      )}

      {isStudent && (isConnected || isSyncing) && (
        <div className="rounded-2xl border border-[#E2E8F0] bg-white px-4 py-3.5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] sm:px-5">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 items-center gap-3">
              <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-emerald-50 text-[#059669] ring-1 ring-emerald-200/80">
                <CheckCircle2 className="size-5" />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm font-semibold text-[#172554]">Calendar Connected</p>
                  {isSyncing ? (
                    <span className="rounded-full border border-blue-200 bg-[#EFF6FF] px-2 py-0.5 text-[10px] font-semibold text-[#1D4ED8]">
                      {syncPhase === "queued" ? "Queued" : "Running"}
                    </span>
                  ) : syncPhase === "failed" ? (
                    <span className="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] font-semibold text-[#DC2626]">
                      Last sync failed
                    </span>
                  ) : (
                    <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-[#059669]">
                      Active
                    </span>
                  )}
                  {lastSync && (
                    <span className="hidden items-center gap-1.5 text-[11px] text-[#64748B] lg:inline-flex">
                      <span>·</span>
                      {lastSync.created !== undefined && <span><strong className="text-[#2563EB]">{lastSync.created}</strong> created</span>}
                      {lastSync.updated !== undefined && <span><strong className="text-[#172554]">{lastSync.updated}</strong> updated</span>}
                      {lastSync.removed !== undefined && <span><strong className="text-[#64748B]">{lastSync.removed}</strong> removed</span>}
                    </span>
                  )}
                </div>
                <p className="truncate text-xs text-[#64748B]">
                  {session?.user?.email ?? "Your Google account"} is linked.
                </p>
              </div>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <button
                id="google-calendar-sync-btn"
                type="button"
                onClick={() => void sync()}
                disabled={isSyncing}
                className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-gradient-to-b from-[#2563EB] to-[#1D4ED8] px-4 py-2 text-xs font-semibold text-white shadow-xs transition-all hover:brightness-105 disabled:opacity-60 sm:flex-initial"
              >
                {isSyncing ? (
                  <>
                    <Loader2 className="size-3.5 animate-spin" />
                    {syncPhase === "queued" ? "Queued for sync…" : "Syncing timetable…"}
                  </>
                ) : (
                  <>
                    <RefreshCw className="size-3.5" />
                    Sync Timetable Now
                  </>
                )}
              </button>

              <button
                id="google-calendar-disconnect-btn"
                type="button"
                onClick={() => void disconnect()}
                disabled={isSyncing}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-red-200 bg-white px-3 py-2 text-xs font-semibold text-[#DC2626] transition-colors hover:bg-red-50 disabled:opacity-60"
              >
                {isSyncing ? <Loader2 className="size-3.5 animate-spin" /> : <Unlink className="size-3.5" />}
                Disconnect Google Calendar
              </button>
            </div>
          </div>

          {lastSync?.errors && lastSync.errors.length > 0 && (
            <div className="mt-3 rounded-xl border border-red-200 bg-red-50 px-3 py-2">
              <p className="text-[11px] font-semibold text-[#DC2626]">Sync warnings</p>
              {lastSync.errors.map((e, i) => (
                <p key={i} className="text-[11px] text-[#DC2626]">{e}</p>
              ))}
            </div>
          )}
        </div>
      )}

      {isStudent ? (
        <SchedulingPreferencesPanel enabled={status === "authenticated" && isStudent} />
      ) : (
        <FacultyAvailabilityPanel enabled={status === "authenticated" && isFaculty} />
      )}
    </WorkspaceShell>
  )
}
