"use client"

import Link from "next/link"
import { useEffect, useMemo, useState, type ReactNode } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import { humanize } from "@/lib/labels"
import { CalendarCheck2, ChevronRight, Download, KeyRound, Lock, LogOut, ShieldCheck, Smartphone, UserRound, type LucideIcon } from "lucide-react"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { ErrorNotice, StatusPill } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { PageLoading } from "@/components/ui/page-loading"
import { InstallAppDialog } from "@/components/features/chat-ui/InstallPromptBanner"
import { usePWAInstall } from "@/hooks/use-pwa-install"
import { signOutHere } from "@/lib/sign-out"
import type { LlmKeysState } from "@/lib/llm-keys-types"

interface CalendarStatusSnapshot {
  available?: boolean
  linked?: boolean
  email?: string | null
  scope?: string | null
}

/** One place to go, with how it stands now. */
function SettingsRow({ href, icon: Icon, title, detail, state }: {
  href: string
  icon: LucideIcon
  title: string
  detail: string
  state?: ReactNode
}) {
  return (
    <Link href={href} className="@container flex items-center gap-4 px-4 py-4 transition-colors first:rounded-t-2xl last:rounded-b-2xl hover:bg-muted focus-visible:-outline-offset-2 sm:px-5">
      <Icon className="size-5 shrink-0 text-aura-cobalt" aria-hidden="true" />
      <span className="flex min-w-0 flex-1 flex-col gap-x-4 gap-y-1 @lg:flex-row @lg:items-center @lg:justify-between">
        <span className="min-w-0">
          <span className="block text-base font-semibold tracking-tight text-foreground">{title}</span>
          <span className="block text-pretty text-sm text-aura-slate">{detail}</span>
        </span>
        {state ? <span className="shrink-0">{state}</span> : null}
      </span>
      <ChevronRight className="size-4 shrink-0 text-quiet" aria-hidden="true" />
    </Link>
  )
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

  const [checking, setChecking] = useState(true)
  const [attempt, setAttempt] = useState(0)
  const [calStatus, setCalStatus] = useState<CalendarStatusSnapshot | null>(null)
  const [llmState, setLlmState] = useState<LlmKeysState | null>(null)
  const [installGuideOpen, setInstallGuideOpen] = useState(false)
  const { canInstall, isInstalled, installing, promptInstall } = usePWAInstall()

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
      if (active) setChecking(false)
    }

    void fetchLiveSnapshots()
    return () => {
      active = false
    }
  }, [signedIn, hasCalendarSettings, attempt])

  const initials = useMemo(
    () => getAlphabeticInitials(session?.user?.name),
    [session?.user?.name],
  )

  if (status === "loading" || status === "unauthenticated" || isGuest) {
    return <PageLoading />
  }

  const quota = llmState?.quota
  const keyCount =
    (llmState?.usage?.byProvider.groq.activeKeyCount ?? (llmState?.keys.groq.set ? 1 : 0)) +
    (llmState?.usage?.byProvider.gemini.activeKeyCount ?? (llmState?.keys.gemini.set ? 1 : 0))
  const someMissing = !checking && (!llmState || (hasCalendarSettings && !calStatus))
  const unavailable = checking ? "Checking…" : "Unavailable"

  return (
    <WorkspaceShell
      section="settings"
      showAdminLink={session?.user?.isAdmin === true && session.user.role !== "admin"}
      activeHref="/settings"
      title="Settings"
      subtitle="Your account, calendar and keys."
      showCalendarSettings={hasCalendarSettings}
      showPulse={isStudent}
      contentClassName="max-w-3xl space-y-6"
    >
      <section aria-label="Account" className="flex items-center gap-4">
        <span aria-hidden="true" className="flex size-14 shrink-0 items-center justify-center rounded-full bg-avatar text-lg font-semibold text-white">
          {initials ?? <UserRound className="size-6" />}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-xl font-semibold tracking-tight text-foreground">{session?.user?.name || "DAU account"}</h2>
          <p className="truncate text-sm text-aura-slate">{session?.user?.email}</p>
          <p className="text-sm text-aura-slate">
            {humanize(role)}
            {session?.user?.erpId ? `, ID ${session.user.erpId}` : ""}
          </p>
        </div>
      </section>

      {someMissing ? (
        <ErrorNotice
          retryLabel="Try again"
          onRetry={() => {
            setChecking(true)
            setAttempt((n) => n + 1)
          }}
        >
          Some of your account details could not be loaded.
        </ErrorNotice>
      ) : null}

      <nav aria-label="Settings" className="divide-y divide-border rounded-2xl border border-border bg-card">
        {hasCalendarSettings ? (
          <SettingsRow
            href="/settings/calendar"
            icon={CalendarCheck2}
            title={isFaculty ? "Calendar and office hours" : "Calendar and study times"}
            detail={isFaculty ? "Google Calendar, office hours and booking rules" : "Google Calendar, study times and how much AURA may do"}
            state={
              <StatusPill tone={calStatus?.linked ? "success" : "neutral"}>
                {!calStatus ? unavailable : calStatus.linked ? "Connected" : "Not connected"}
              </StatusPill>
            }
          />
        ) : null}
        <SettingsRow
          href="/settings/api-keys"
          icon={KeyRound}
          title="API keys and limits"
          detail={
            !llmState ? "Your own Groq and Gemini keys"
            : keyCount > 0 ? `${keyCount} of your own ${keyCount === 1 ? "keys is" : "keys are"} in use`
            : "Add your own key to ask more questions a day"
          }
          state={
            <StatusPill tone={quota && quota.limit !== null && quota.remaining === 0 ? "warning" : "neutral"}>
              {!quota ? unavailable : quota.limit === null ? "No daily limit" : `${quota.remaining ?? 0} of ${quota.limit} questions left`}
            </StatusPill>
          }
        />
        <SettingsRow href="/settings/security" icon={Lock} title="Security" detail="Two-factor login and the devices you are signed in on" />
        <SettingsRow href="/settings/privacy" icon={ShieldCheck} title="Privacy" detail="What AURA keeps about you, and how to delete it" />
      </nav>

      <section aria-label="App installation" className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-border bg-card px-4 py-4 sm:px-5">
        <div className="flex min-w-0 items-center gap-4">
          <Smartphone className="size-5 shrink-0 text-aura-cobalt" aria-hidden="true" />
          <div className="min-w-0">
            <h2 className="text-base font-semibold tracking-tight text-foreground">AURA app</h2>
            <p className="text-pretty text-sm text-aura-slate">
              {isInstalled
                ? "AURA is installed on this device."
                : "Add AURA to your home screen or desktop for one-tap access."}
            </p>
          </div>
        </div>
        {isInstalled ? (
          <StatusPill tone="success">Installed</StatusPill>
        ) : canInstall ? (
          <Button
            variant="outline"
            size="sm"
            disabled={installing}
            onClick={() => {
              void promptInstall()
            }}
          >
            <Download aria-hidden="true" />
            {installing ? "Installing…" : "Install app"}
          </Button>
        ) : (
          <Button variant="outline" size="sm" onClick={() => setInstallGuideOpen(true)}>
            How to install
          </Button>
        )}
      </section>

      <InstallAppDialog open={installGuideOpen} onClose={() => setInstallGuideOpen(false)} />

      <Button variant="outline" onClick={() => void signOutHere()}>
        <LogOut aria-hidden="true" /> Sign out
      </Button>
    </WorkspaceShell>
  )
}
