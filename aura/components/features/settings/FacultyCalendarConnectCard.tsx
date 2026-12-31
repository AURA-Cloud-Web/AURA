"use client"

import { useState } from "react"
import { Loader2 } from "lucide-react"
import { StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { OptionCard } from "@/components/ui/option-card"
import type { CalendarSyncStatus, ConnectOptions } from "@/hooks/use-google-calendar-sync"

interface FacultyCalendarConnectCardProps {
  status: CalendarSyncStatus
  email?: string | null
  canWriteCalendar: boolean
  onConnect: (opts?: ConnectOptions) => Promise<void>
  onDisconnect: () => Promise<void>
}

export function FacultyCalendarConnectCard({
  status,
  email,
  canWriteCalendar,
  onConnect,
  onDisconnect,
}: FacultyCalendarConnectCardProps) {
  const [selectedScope, setSelectedScope] = useState<"readonly" | "events">(
    canWriteCalendar ? "events" : "readonly",
  )

  const isSyncing = status === "syncing"
  const isConnected = status === "connected" || isSyncing

  const link = () =>
    void onConnect({ returnTo: "/settings/calendar", reason: "faculty_connect", scope: selectedScope })

  return (
    <SurfaceCard>
      <div className="flex flex-wrap items-center gap-2.5">
        <h2 className="text-base font-semibold tracking-tight text-foreground">Google Calendar</h2>
        <StatusPill tone={isConnected ? "success" : "neutral"}>{isConnected ? "Connected" : "Not connected"}</StatusPill>
      </div>
      <p className="mt-1 text-sm text-aura-slate [overflow-wrap:anywhere]">
        {isConnected
          ? `${email ?? "Your Google account"} is linked. AURA ${canWriteCalendar ? "can add confirmed meetings to it" : "only sees when you are busy"}.`
          : "Connect it so that students cannot book you when you are busy."}
      </p>

      <div role="radiogroup" aria-label="Faculty Google Calendar access scope" className="mt-4 grid gap-2 sm:grid-cols-2">
        <OptionCard name="FacultyCalendarConnectCard" checked={selectedScope === "readonly"} onSelect={() => setSelectedScope("readonly")} title="Read-only availability">
          AURA sees when you are busy, not what the event is, and writes nothing.
        </OptionCard>
        <OptionCard name="FacultyCalendarConnectCard" checked={selectedScope === "events"} onSelect={() => setSelectedScope("events")} title="Add meetings too">
          AURA also adds, moves and sends invites for the meetings you confirm.
        </OptionCard>
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        {isConnected ? (
          <>
            <Button variant="outline" disabled={isSyncing} onClick={link}>Update permission</Button>
            <Button id="google-calendar-disconnect-btn" variant="destructive" onClick={() => void onDisconnect()} disabled={isSyncing} aria-label="Disconnect Google Calendar">
              {isSyncing ? <Loader2 className="animate-spin" /> : null} Disconnect
            </Button>
          </>
        ) : (
          <Button id="google-calendar-connect-btn" onClick={link}>Connect Google Calendar</Button>
        )}
      </div>
    </SurfaceCard>
  )
}
