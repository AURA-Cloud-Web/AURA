"use client"

import { useState } from "react"
import { CalendarCheck2, CalendarX2, CheckCircle2, Loader2, Shield, Unlink } from "lucide-react"
import { cn } from "@/lib/utils"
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

  const scopeSelector = (
    <div role="radiogroup" aria-label="Faculty Google Calendar access scope" className="mb-5 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
      <button
        type="button"
        role="radio"
        aria-checked={selectedScope === "readonly"}
        onClick={() => setSelectedScope("readonly")}
        className={cn(
          "flex flex-col rounded-xl border p-3.5 text-left transition-colors",
          selectedScope === "readonly"
            ? "border-theme-yellow/50 bg-theme-yellow/10"
            : "border-theme-gray-light bg-theme-black/30 hover:border-theme-gray-lighter",
        )}
      >
        <span className="text-xs font-semibold text-neutral-100">Read-only availability (default)</span>
        <span className="mt-1 text-[11px] leading-relaxed text-neutral-400">
          Reads Google Calendar free/busy blocks so AURA avoids double-booking without writing events.
        </span>
      </button>

      <button
        type="button"
        role="radio"
        aria-checked={selectedScope === "events"}
        onClick={() => setSelectedScope("events")}
        className={cn(
          "flex flex-col rounded-xl border p-3.5 text-left transition-colors",
          selectedScope === "events"
            ? "border-theme-yellow/50 bg-theme-yellow/10"
            : "border-theme-gray-light bg-theme-black/30 hover:border-theme-gray-lighter",
        )}
      >
        <span className="text-xs font-semibold text-neutral-100">Enable direct booking invites (calendar.events)</span>
        <span className="mt-1 text-[11px] leading-relaxed text-neutral-400">
          Opt in to let AURA create, reschedule, and send Google Calendar invites for confirmed bookings.
        </span>
      </button>
    </div>
  )

  if (!isConnected) {
    return (
      <div className="overflow-hidden rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-6 shadow-2xl backdrop-blur-xl">
        <div className="mb-5 flex items-center gap-3">
          <div className="flex size-12 items-center justify-center rounded-xl bg-neutral-800">
            <CalendarX2 className="size-6 text-neutral-400" />
          </div>
          <div>
            <p className="text-sm font-semibold text-neutral-100">Google Calendar Not Linked</p>
            <p className="text-xs text-neutral-400">
              Link your Google Calendar so student bookings respect your real busy schedule.
            </p>
          </div>
        </div>

        {scopeSelector}

        <button
          id="google-calendar-connect-btn"
          type="button"
          onClick={() =>
            void onConnect({
              returnTo: "/settings/calendar",
              reason: "faculty_connect",
              scope: selectedScope,
            })
          }
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow py-3 text-sm font-bold text-black transition-opacity hover:opacity-90"
        >
          <CalendarCheck2 className="size-4" />
          Connect Google Calendar
        </button>
      </div>
    )
  }

  return (
    <div className="overflow-hidden rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-6 shadow-2xl backdrop-blur-xl">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex size-12 items-center justify-center rounded-xl bg-green-500/10 ring-1 ring-green-500/20">
            <CheckCircle2 className="size-6 text-green-400" />
          </div>
          <div>
            <p className="text-sm font-semibold text-neutral-100">Calendar Connected</p>
            <p className="text-xs text-neutral-400">{email ?? "Your Google account"} is linked.</p>
          </div>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-theme-yellow/30 bg-theme-yellow/10 px-3 py-1 text-[11px] font-semibold text-theme-yellow">
          <Shield className="size-3" />
          {canWriteCalendar ? "calendar.events enabled" : "Read-only availability"}
        </span>
      </div>

      {scopeSelector}

      <div className="flex flex-col gap-3">
        <button
          type="button"
          disabled={isSyncing}
          onClick={() =>
            void onConnect({
              returnTo: "/settings/calendar",
              reason: "faculty_connect",
              scope: selectedScope,
            })
          }
          className="flex w-full items-center justify-center gap-2 rounded-xl border border-theme-yellow/40 bg-theme-yellow/10 py-2.5 text-xs font-semibold text-theme-yellow transition-colors hover:bg-theme-yellow/20 disabled:opacity-60"
        >
          <CalendarCheck2 className="size-4" />
          Update Calendar Permission Scope
        </button>

        <button
          id="google-calendar-disconnect-btn"
          type="button"
          onClick={() => void onDisconnect()}
          disabled={isSyncing}
          className="flex w-full items-center justify-center gap-2 rounded-xl border border-theme-red/30 bg-theme-red/5 py-2.5 text-xs font-semibold text-theme-red transition-all hover:bg-theme-red/10 disabled:opacity-60"
        >
          {isSyncing ? <Loader2 className="size-3.5 animate-spin" /> : <Unlink className="size-3.5" />}
          Disconnect Google Calendar
        </button>
      </div>
    </div>
  )
}
