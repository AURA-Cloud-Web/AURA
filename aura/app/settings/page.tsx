"use client"

import Link from "next/link"
import { useEffect, useMemo, useState } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import {
  ArrowUpRight,
  CalendarCheck2,
  CheckCircle2,
  KeyRound,
  Loader2,
  ShieldCheck,
  Sliders,
  UserCheck,
} from "lucide-react"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"
import type { LlmKeysState } from "@/lib/llm-keys-types"

interface CalendarStatusSnapshot {
  available?: boolean
  linked?: boolean
  email?: string | null
  scope?: string | null
}

function formatCompact(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0"
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}K`
  return value.toLocaleString("en-IN")
}

function formatScopeLabel(scope: string | null | undefined): string {
  if (!scope) return "Not granted"
  const parts = scope
    .trim()
    .split(/\s+/)
    .map((token) => token.split("/").pop() || token)
    .filter(Boolean)
  if (parts.length === 0) return "Not granted"
  return parts.join(", ")
}

function getAlphabeticInitials(name: string | null | undefined): string | null {
  const cleaned = (name || "").trim()
  if (!cleaned || !/[A-Za-z]/.test(cleaned)) return null
  const words = cleaned
    .split(/\s+/)
    .map((w) => w.replace(/[^A-Za-z]/g, ""))
    .filter(Boolean)
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase()
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase()
  return null
}

export default function SettingsHubPage() {
  const { data: session, status } = useSession()
  const router = useRouter()

  const isGuest = session?.user?.role === "guest"
  const signedIn = status === "authenticated" && !isGuest

  const [calStatus, setCalStatus] = useState<CalendarStatusSnapshot | null>(null)
  const [llmState, setLlmState] = useState<LlmKeysState | null>(null)

  const role = (session?.user?.role as string) || ""
  const isStudent = role === "student"
  const isFaculty = role.startsWith("faculty") || role.startsWith("dean") || role === "registrar"
  const hasCalendarSettings = isStudent || isFaculty

  useEffect(() => {
    if (status === "unauthenticated" || isGuest) {
      router.push("/login")
    }
  }, [status, isGuest, router])

  useEffect(() => {
    if (!signedIn) return
    let active = true

    const fetchLiveSnapshots = async () => {
      const jobs: Promise<void>[] = [
        fetch("/api/settings/llm-keys", { cache: "no-store" })
          .then((r) => (r.ok ? r.json() : null))
          .then((payload) => {
            if (active && payload?.keys) setLlmState(payload as LlmKeysState)
          })
          .catch(() => {}),
      ]
      if (hasCalendarSettings) {
        jobs.push(
          fetch("/api/calendar/status", { cache: "no-store" })
            .then((r) => (r.ok ? r.json() : null))
            .then((payload) => {
              if (active && payload && typeof payload === "object") {
                setCalStatus(payload as CalendarStatusSnapshot)
              }
            })
            .catch(() => {}),
        )
      }
      await Promise.all(jobs)
    }

    void fetchLiveSnapshots()
    return () => {
      active = false
    }
  }, [signedIn, hasCalendarSettings])

  const initials = useMemo(
    () => getAlphabeticInitials(session?.user?.name),
    [session?.user?.name],
  )

  if (status === "loading" || status === "unauthenticated" || isGuest) {
    return (
      <div className="flex h-[100dvh] items-center justify-center bg-[#F7F9FC]">
        <Loader2 className="size-7 animate-spin text-[#2563EB]" />
      </div>
    )
  }

  const quota = llmState?.quota
  const quotaPct =
    quota && quota.limit !== null && quota.limit > 0
      ? Math.min(100, Math.round(((quota.remaining ?? 0) / quota.limit) * 100))
      : 100
  const groqCount =
    llmState?.usage?.byProvider.groq.activeKeyCount ?? (llmState?.keys.groq.set ? 1 : 0)
  const geminiCount =
    llmState?.usage?.byProvider.gemini.activeKeyCount ?? (llmState?.keys.gemini.set ? 1 : 0)
  const activeKeyTotal = groqCount + geminiCount
  const todayTokens = llmState?.usage?.todayTokens ?? 0
  const scopeLabel = formatScopeLabel(calStatus?.scope)

  return (
    <WorkspaceShell
      section="settings"
      activeHref="/settings"
      title="Settings"
      subtitle="Account status, calendar sync, API keys, and privacy permissions."
      badge="Overview"
      showCalendarSettings={hasCalendarSettings}
      contentClassName="max-w-6xl space-y-4"
    >
      {/* Account Identity Banner */}
      <div className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-[#172554] via-[#1E3A8A] to-[#1D4ED8] px-5 py-4 text-white shadow-[0_8px_24px_-8px_rgba(23,37,84,0.28)]">
        <div className="relative flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3.5">
            <div className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-white/15 text-sm font-bold tracking-wide text-white ring-1 ring-white/25">
              {initials ? initials : <UserCheck className="size-5 text-white" />}
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="truncate text-base font-semibold tracking-tight text-white">
                  {session?.user?.name || "DAU Account"}
                </h2>
                <span className="inline-flex items-center rounded-md bg-white/15 px-2 py-0.5 text-[11px] font-medium capitalize text-blue-100 ring-1 ring-white/20">
                  {role.replace(/_/g, " ")}
                </span>
                <span className="inline-flex items-center gap-1 rounded-md bg-emerald-400/20 px-2 py-0.5 text-[11px] font-medium text-emerald-200 ring-1 ring-emerald-300/30">
                  <CheckCircle2 className="size-3" />
                  Verified
                </span>
              </div>
              <p className="mt-0.5 truncate text-xs text-blue-100/85">
                {session?.user?.email}
                {session?.user?.erpId ? ` · ERP ${session.user.erpId}` : ""}
              </p>
            </div>
          </div>

          <Link
            href="/dashboard"
            className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-white px-3.5 py-2 text-xs font-semibold text-[#172554] shadow-xs transition-colors hover:bg-[#EFF6FF]"
          >
            <Sliders className="size-3.5 text-[#2563EB]" />
            Open Dashboard
          </Link>
        </div>
      </div>

      {/* Aligned 3-Column Bento Grid */}
      <div
        className={`grid grid-cols-1 gap-4 ${
          hasCalendarSettings ? "lg:grid-cols-3" : "lg:grid-cols-2"
        }`}
      >
        {/* Card 1: Calendar & Scheduling */}
        {hasCalendarSettings && (
          <SurfaceCard
            padding="md"
            className="flex h-full flex-col justify-between gap-4 transition-colors hover:border-[#93C5FD]"
          >
            <div className="flex flex-1 flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex size-9 items-center justify-center rounded-xl bg-[#EFF6FF] text-[#2563EB] ring-1 ring-blue-200/80">
                  <CalendarCheck2 className="size-4" />
                </span>
                <StatusPill tone={calStatus?.linked ? "success" : "neutral"}>
                  {calStatus?.linked ? "Connected" : "Not linked"}
                </StatusPill>
              </div>

              <div>
                <h3 className="text-sm font-semibold text-[#172554]">
                  {isFaculty
                    ? "Calendar, Office Hours & Booking Policy"
                    : "Calendar, Preferences & Automation"}
                </h3>
                <p className="mt-1 min-h-[36px] text-xs leading-relaxed text-[#64748B]">
                  {isFaculty
                    ? "Connect Google Calendar, manage office hours, and set booking rules."
                    : "Sync your timetable, set preferred study windows, and choose automation level."}
                </p>
              </div>

              <div className="mt-auto flex min-h-[78px] flex-col justify-center gap-2 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3.5 py-2.5 text-xs">
                <div className="flex items-center justify-between gap-3">
                  <span className="shrink-0 text-[#64748B]">Sync status</span>
                  <span className="truncate font-semibold text-[#172554]">
                    {calStatus?.linked ? "Active" : "Not connected"}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-3">
                  <span className="shrink-0 text-[#64748B]">Scope</span>
                  <span
                    title={calStatus?.scope ?? undefined}
                    className="min-w-0 truncate font-mono text-[11px] font-medium text-[#1D4ED8]"
                  >
                    {scopeLabel}
                  </span>
                </div>
              </div>
            </div>

            <Link
              href="/settings/calendar"
              className="group inline-flex h-10 items-center justify-between rounded-xl border border-[#E2E8F0] bg-white px-3.5 text-xs font-semibold text-[#172554] transition-colors hover:border-[#2563EB] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
            >
              <span>Configure Calendar</span>
              <ArrowUpRight className="size-4 text-[#2563EB] transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5" />
            </Link>
          </SurfaceCard>
        )}

        {/* Card 2: API Keys & Daily Limit */}
        <SurfaceCard
          padding="md"
          className="flex h-full flex-col justify-between gap-4 transition-colors hover:border-[#93C5FD]"
        >
          <div className="flex flex-1 flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex size-9 items-center justify-center rounded-xl bg-[#EFF6FF] text-[#2563EB] ring-1 ring-blue-200/80">
                <KeyRound className="size-4" />
              </span>
              <StatusPill tone={activeKeyTotal > 0 ? "blue" : "neutral"}>
                {activeKeyTotal > 0
                  ? `${activeKeyTotal} active ${activeKeyTotal === 1 ? "key" : "keys"}`
                  : "Platform tier"}
              </StatusPill>
            </div>

            <div>
              <h3 className="text-sm font-semibold text-[#172554]">API Keys & Daily Limit</h3>
              <p className="mt-1 min-h-[36px] text-xs leading-relaxed text-[#64748B]">
                Manage Groq and Gemini API keys, automatic failover, and token usage.
              </p>
            </div>

            <div className="mt-auto flex min-h-[78px] flex-col justify-center gap-2 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3.5 py-2.5 text-xs">
              <div className="flex items-center justify-between gap-3">
                <span className="shrink-0 text-[#64748B]">Daily questions</span>
                <span className="truncate font-semibold text-[#172554]">
                  {quota
                    ? quota.limit === null
                      ? "Unlimited"
                      : `${quota.remaining ?? 0} / ${quota.limit} left`
                    : "—"}
                </span>
              </div>
              {quota && quota.limit !== null && (
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                  <div
                    className="h-full rounded-full bg-[#2563EB] transition-all"
                    style={{ width: `${quotaPct}%` }}
                  />
                </div>
              )}
              <div className="flex items-center justify-between gap-3">
                <span className="shrink-0 text-[#64748B]">Tokens today</span>
                <span className="truncate font-semibold text-[#172554]">
                  {formatCompact(todayTokens)} · {groqCount} Groq, {geminiCount} Gemini
                </span>
              </div>
            </div>
          </div>

          <Link
            href="/settings/api-keys"
            className="group inline-flex h-10 items-center justify-between rounded-xl border border-[#E2E8F0] bg-white px-3.5 text-xs font-semibold text-[#172554] transition-colors hover:border-[#2563EB] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
          >
            <span>Manage Keys & Usage</span>
            <ArrowUpRight className="size-4 text-[#2563EB] transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5" />
          </Link>
        </SurfaceCard>

        {/* Card 3: Privacy & Data Sharing */}
        <SurfaceCard
          padding="md"
          className="flex h-full flex-col justify-between gap-4 transition-colors hover:border-[#93C5FD]"
        >
          <div className="flex flex-1 flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex size-9 items-center justify-center rounded-xl bg-[#EFF6FF] text-[#2563EB] ring-1 ring-blue-200/80">
                <ShieldCheck className="size-4" />
              </span>
              <StatusPill tone="success">Protected</StatusPill>
            </div>

            <div>
              <h3 className="text-sm font-semibold text-[#172554]">Privacy & Data Sharing</h3>
              <p className="mt-1 min-h-[36px] text-xs leading-relaxed text-[#64748B]">
                Control which faculty members can view your academic snapshot.
              </p>
            </div>

            <div className="mt-auto flex min-h-[78px] flex-col justify-center gap-2 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3.5 py-2.5 text-xs">
              <div className="flex items-center justify-between gap-3">
                <span className="shrink-0 text-[#64748B]">Key vault</span>
                <span className="truncate font-semibold text-[#172554]">
                  {llmState?.storageReady === false ? "Disabled" : "Fernet encrypted"}
                </span>
              </div>
              <div className="flex items-center justify-between gap-3">
                <span className="shrink-0 text-[#64748B]">Faculty sharing</span>
                <span className="truncate font-semibold text-[#172554]">Per-faculty consent</span>
              </div>
            </div>
          </div>

          <Link
            href="/settings/privacy"
            className="group inline-flex h-10 items-center justify-between rounded-xl border border-[#E2E8F0] bg-white px-3.5 text-xs font-semibold text-[#172554] transition-colors hover:border-[#2563EB] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
          >
            <span>Manage Permissions</span>
            <ArrowUpRight className="size-4 text-[#2563EB] transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5" />
          </Link>
        </SurfaceCard>
      </div>

      {/* System Status Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#E2E8F0] bg-white px-4 py-2.5 text-xs text-[#64748B]">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span className="inline-flex items-center gap-1.5 font-medium text-[#1E293B]">
            <span className="size-2 rounded-full bg-[#059669]" />
            DAU SSO Active
          </span>
          <span className="text-[#CBD5E1]" aria-hidden="true">
            ·
          </span>
          <span>Vault: {llmState?.storageReady === false ? "Disabled" : "Encrypted"}</span>
          <span className="text-[#CBD5E1]" aria-hidden="true">
            ·
          </span>
          <span>Quota resets 5:30 AM IST</span>
        </div>
        <span className="text-[11px] font-medium text-[#94A3B8]">DAU · AURA</span>
      </div>
    </WorkspaceShell>
  )
}
