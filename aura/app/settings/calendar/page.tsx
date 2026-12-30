"use client"

import Link from "next/link"
import { useEffect } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import { Loader2, RefreshCw } from "lucide-react"
import { ErrorNotice, StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"
import { Button, buttonVariants } from "@/components/ui/button"
import { PageLoading } from "@/components/ui/page-loading"
import { PageMessage } from "@/components/ui/page-message"
import { CardsSkeleton } from "@/components/ui/skeleton"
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
    return <PageLoading />
  }

  if (!canUseCalendarSettings) {
    return (
      <PageMessage title="Only for students and faculty" actions={<Link href="/" className={buttonVariants()}>Back to chat</Link>}>
        Google Calendar settings need a student or faculty account.
      </PageMessage>
    )
  }

  const isLoading = calStatus === "loading"
  const isSyncing = calStatus === "syncing"
  const isConnected = calStatus === "connected"
  const isNotConnected = calStatus === "not_connected"

  return (
    <WorkspaceShell
      section="settings"
      showAdminLink={session?.user?.isAdmin === true && session.user.role !== "admin"}
      activeHref="/settings/calendar"
      title={isFaculty ? "Calendar and office hours" : "Calendar and study times"}
      subtitle={
        isFaculty
          ? "When students can meet you, and what AURA sees of your calendar."
          : "Your classes in Google Calendar, and when AURA may plan study time."
      }
      showCalendarSettings={true}
      showPulse={isStudent}
      contentClassName="max-w-5xl space-y-5"
    >
      {error ? <ErrorNotice>{error}</ErrorNotice> : null}

      {calStatus === "unavailable" ? (
        <SurfaceCard className="text-sm text-aura-slate">Google Calendar is not available on this server yet.</SurfaceCard>
      ) : null}

      {isLoading && (
        <CardsSkeleton label="Checking Google Calendar connection…" count={1} cardClassName="h-44" />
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

      {isStudent && isNotConnected ? (
        <SurfaceCard className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-base font-semibold tracking-tight text-foreground">Google Calendar is not connected</h2>
            <p className="mt-1 max-w-prose text-sm text-aura-slate">
              Connect your DAU Google account to see your classes and rooms in your calendar, with reminders on your phone.
            </p>
          </div>
          <Button id="google-calendar-connect-btn" onClick={() => void connect({ returnTo: "/settings/calendar" })}>
            Connect Google Calendar
          </Button>
        </SurfaceCard>
      ) : null}

      {isStudent && (isConnected || isSyncing) ? (
        <SurfaceCard>
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="text-base font-semibold tracking-tight text-foreground">Google Calendar</h2>
                <StatusPill tone={isSyncing ? "blue" : syncPhase === "failed" ? "error" : "success"}>
                  {isSyncing ? (syncPhase === "queued" ? "Queued" : "Running") : syncPhase === "failed" ? "Last sync failed" : "Connected"}
                </StatusPill>
              </div>
              <p className="mt-1 text-sm text-aura-slate [overflow-wrap:anywhere]">
                {session?.user?.email ?? "Your Google account"} is linked.
                {lastSync ? ` Last sync: ${lastSync.created ?? 0} added, ${lastSync.updated ?? 0} changed, ${lastSync.removed ?? 0} removed.` : ""}
              </p>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Button id="google-calendar-sync-btn" onClick={() => void sync()} disabled={isSyncing}>
                {isSyncing ? <Loader2 className="animate-spin" /> : <RefreshCw aria-hidden="true" />}
                {isSyncing ? (syncPhase === "queued" ? "Queued for sync…" : "Syncing timetable…") : "Sync timetable now"}
              </Button>
              <Button id="google-calendar-disconnect-btn" variant="destructive" onClick={() => void disconnect()} disabled={isSyncing} aria-label="Disconnect Google Calendar">
                Disconnect
              </Button>
            </div>
          </div>

          {lastSync?.errors && lastSync.errors.length > 0 ? (
            <div className="mt-4 rounded-lg bg-red-50 px-4 py-3 text-sm text-destructive">
              <p className="font-semibold">Some classes were not synced</p>
              {lastSync.errors.map((e, i) => <p key={i}>{e}</p>)}
            </div>
          ) : null}
        </SurfaceCard>
      ) : null}

      {isStudent ? (
        <SchedulingPreferencesPanel enabled={status === "authenticated" && isStudent} />
      ) : (
        <FacultyAvailabilityPanel enabled={status === "authenticated" && isFaculty} />
      )}
    </WorkspaceShell>
  )
}
