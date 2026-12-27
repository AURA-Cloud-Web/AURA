"use client"

import dynamic from "next/dynamic"
import { useState, useEffect } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import {
  ArrowRight,
  Eye,
  EyeOff,
  CalendarDays,
  Target,
  CalendarCheck,
  Sparkles,
  CalendarCheck2,
  MessageSquare,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { DashboardTabs } from "@/components/features/dashboard/DashboardTabs"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { TimetableCard } from "@/components/features/dashboard/TimetableCard"
import { InstallPromptBanner } from "@/components/features/chat-ui/InstallPromptBanner"
import { NotificationToggle } from "@/components/features/dashboard/NotificationToggle"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import { chatStorageKeys } from "@/lib/auth/chat-storage"
import { CardsSkeleton } from "@/components/ui/skeleton"

// The timetable is what opens first. The other tabs load when they are opened.
const loading = () => <CardsSkeleton label="Loading…" cardClassName="h-40" />
const CalendarGoalsDashboard = dynamic(() => import("@/components/features/dashboard/CalendarGoalsDashboard").then(m => m.CalendarGoalsDashboard), { loading })
const BookingsDashboardPanel = dynamic(() => import("@/components/features/dashboard/BookingsDashboardPanel").then(m => m.BookingsDashboardPanel), { loading })
const SharedEventsPanel = dynamic(() => import("@/components/features/dashboard/SharedEventsPanel").then(m => m.SharedEventsPanel), { loading })

interface StudentAcademicDashboardProps {
  userName: string
  departmentName?: string
  storageScope: string
  isAdmin?: boolean
}

const QUICK_PROMPTS = [
  "What's my next class today?",
  "Show my full weekly timetable",
  "Which electives am I registered for?",
  "When is the next exam?",
]

export function StudentAcademicDashboard({
  userName,
  departmentName,
  storageScope,
  isAdmin = false,
}: StudentAcademicDashboardProps) {
  const router = useRouter()
  const [activeTab, setActiveTab] = useState<"timetable" | "goals" | "appointments" | "events">("timetable")
  const [showTimetable, setShowTimetable] = useState(true)
  const [isMounted, setIsMounted] = useState(false)
  const [preferredName, setPreferredName] = useState(userName)
  const goalsState = useSchedulingGoals({
    enabled: true,
    streamEvents: activeTab === "goals",
  })
  const { pendingApprovals, goals } = goalsState
  const activeGoalsCount = goals.filter((g) => g.status === "ACTIVE").length

  useEffect(() => {
    setIsMounted(true)
    if (typeof window !== "undefined") {
      const tabParam = new URLSearchParams(window.location.search).get("tab")
      if (tabParam === "goals" || tabParam === "appointments" || tabParam === "events") {
        setActiveTab(tabParam)
      }
    }
    const saved = localStorage.getItem("aura_dashboard_show_timetable")
    if (saved !== null) {
      setShowTimetable(saved === "true")
    }
    try {
      const rawProfile = localStorage.getItem(chatStorageKeys(storageScope).profile)
      if (rawProfile) {
        const profile = JSON.parse(rawProfile)
        if (profile.name) {
          setPreferredName(profile.name)
        }
      }
    } catch {
      // ignore parse errors
    }
  }, [storageScope])

  const handleToggleTimetable = () => {
    const next = !showTimetable
    setShowTimetable(next)
    localStorage.setItem("aura_dashboard_show_timetable", next.toString())
  }

  const handleSelectPrompt = (text: string) => {
    router.push(`/?prompt=${encodeURIComponent(text)}`)
  }

  const tabs = [
    { id: "timetable" as const, label: "Timetable", shortLabel: "Timetable", icon: CalendarDays },
    { id: "goals" as const, label: "Goals & Automation", shortLabel: "Goals", icon: Target, badge: pendingApprovals.length },
    { id: "appointments" as const, label: "Appointments & Meetings", shortLabel: "Meetings", icon: CalendarCheck },
    { id: "events" as const, label: "Campus Events", shortLabel: "Events", icon: Sparkles },
  ]

  return (
    <>
      <WorkspaceShell
        section="dashboard"
        title={`Welcome back, ${preferredName}!`}
        subtitle={departmentName || "Student dashboard"}
        badge={isAdmin ? "Student + Admin" : "Student"}
        showAdminLink={isAdmin}
        headerActions={
          <div className="flex items-center gap-2">
            {isMounted && activeTab === "timetable" ? (
              <button
                type="button"
                onClick={handleToggleTimetable}
                className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-3 py-1.5 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
                aria-label={showTimetable ? "Hide Timetable" : "Show Timetable"}
                title={showTimetable ? "Hide Timetable" : "Show Timetable"}
              >
                {showTimetable ? (
                  <>
                    <EyeOff className="size-3.5" />
                    <span className="hidden sm:inline">Hide Timetable</span>
                  </>
                ) : (
                  <>
                    <Eye className="size-3.5 text-aura-cobalt" />
                    <span className="hidden sm:inline">Show Timetable</span>
                  </>
                )}
              </button>
            ) : null}
            <NotificationToggle />
          </div>
        }
        subNav={
          <DashboardTabs
            label="Dashboard sections"
            tabs={tabs}
            active={activeTab}
            onSelect={id => {
              setActiveTab(id)
              const url = new URL(window.location.href)
              if (id === "timetable") url.searchParams.delete("tab")
              else url.searchParams.set("tab", id)
              window.history.replaceState(null, "", url)
            }}
          />
        }
      >
        {activeTab === "goals" ? (
          <CalendarGoalsDashboard enabled={true} goalsState={goalsState} />
        ) : activeTab === "appointments" ? (
          <BookingsDashboardPanel enabled={true} isFaculty={false} />
        ) : activeTab === "events" ? (
          <SharedEventsPanel enabled={true} />
        ) : (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* Primary Timetable & Overview Pane */}
            <div className={cn(!isMounted || showTimetable ? "lg:col-span-8" : "lg:col-span-12")}>
              {(!isMounted || showTimetable) ? (
                <TimetableCard
                  activeGoalsCount={activeGoalsCount}
                  pendingApprovalsCount={pendingApprovals.length}
                  onOpenGoals={() => setActiveTab("goals")}
                />
              ) : (
                <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-input bg-card p-10 text-center">
                  <CalendarDays className="mb-3 size-8 text-aura-cobalt" />
                  <p className="text-sm font-semibold text-aura-navy">Timetable hidden</p>
                  <p className="mt-1 text-xs text-quiet">
                    Click &ldquo;Show Timetable&rdquo; in the top bar anytime to view your weekly schedule.
                  </p>
                </div>
              )}
            </div>

            {/* Right Utility Column (Quick AI Prompts + Calendar Shortcut) */}
            <div className={cn("space-y-4", !isMounted || showTimetable ? "lg:col-span-4" : "lg:col-span-12")}>
              <section className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
                <div className="mb-3 flex items-center gap-2">
                  <span className="inline-flex size-7 items-center justify-center rounded-lg bg-accent text-aura-cobalt">
                    <MessageSquare className="size-3.5" />
                  </span>
                  <h3 className="text-xs font-bold uppercase tracking-wider text-aura-navy">
                    Quick Actions
                  </h3>
                </div>
                <div className="space-y-2">
                  {QUICK_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => handleSelectPrompt(prompt)}
                      className="group flex w-full items-center justify-between gap-2 rounded-xl border border-border bg-aura-surface-subtle px-3.5 py-2.5 text-left text-xs font-medium text-aura-navy-soft transition-all hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
                    >
                      <span>{prompt}</span>
                      <ArrowRight className="size-3.5 shrink-0 text-quiet transition-transform group-hover:translate-x-0.5 group-hover:text-aura-cobalt" />
                    </button>
                  ))}
                </div>
              </section>

              <section className="rounded-2xl border border-blue-200/80 bg-accent/60 p-5">
                <div className="flex items-start gap-3">
                  <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-xl bg-card text-aura-cobalt shadow-2xs ring-1 ring-border">
                    <CalendarCheck2 className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <h3 className="text-sm font-semibold text-aura-navy">Google Calendar Sync</h3>
                    <p className="mt-1 text-xs leading-relaxed text-quiet">
                      Keep your timetable and study sessions synced automatically with reminders.
                    </p>
                    <Link
                      href="/settings/calendar"
                      className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-aura-cobalt hover:text-aura-cobalt-hover hover:underline"
                    >
                      Configure Calendar <ArrowRight className="size-3.5" />
                    </Link>
                  </div>
                </div>
              </section>
            </div>
          </div>
        )}
      </WorkspaceShell>
      <InstallPromptBanner />
    </>
  )
}
