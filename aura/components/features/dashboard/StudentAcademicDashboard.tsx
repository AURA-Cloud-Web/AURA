"use client"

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
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { TimetableCard } from "@/components/features/dashboard/TimetableCard"
import { CalendarGoalsDashboard } from "@/components/features/dashboard/CalendarGoalsDashboard"
import { BookingsDashboardPanel } from "@/components/features/dashboard/BookingsDashboardPanel"
import { SharedEventsPanel } from "@/components/features/dashboard/SharedEventsPanel"
import { InstallPromptBanner } from "@/components/features/chat-ui/InstallPromptBanner"
import { NotificationToggle } from "@/components/features/dashboard/NotificationToggle"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import { chatStorageKeys } from "@/lib/auth/chat-storage"

interface StudentAcademicDashboardProps {
  userName: string
  departmentName?: string
  storageScope: string
}

const QUICK_PROMPTS = [
  "What's my next class today?",
  "Show my full weekly timetable",
  "Which electives am I registered for?",
  "When is the next exam?",
]

export function StudentAcademicDashboard({
  userName,
  departmentName = "Information & Communication Technology",
  storageScope,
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
    { id: "timetable" as const, label: "Timetable", icon: CalendarDays },
    { id: "goals" as const, label: "Goals & Automation", icon: Target, badge: pendingApprovals.length },
    { id: "appointments" as const, label: "Appointments & Meetings", icon: CalendarCheck },
    { id: "events" as const, label: "Campus Events", icon: Sparkles },
  ]

  return (
    <>
      <WorkspaceShell
        section="dashboard"
        title={`Welcome back, ${preferredName}!`}
        subtitle={`Student · ${departmentName}`}
        badge="Student"
        headerActions={
          <div className="flex items-center gap-2">
            {isMounted && activeTab === "timetable" ? (
              <button
                type="button"
                onClick={handleToggleTimetable}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-1.5 text-xs font-semibold text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
                title={showTimetable ? "Hide Timetable" : "Show Timetable"}
              >
                {showTimetable ? (
                  <>
                    <EyeOff className="size-3.5" />
                    <span className="hidden sm:inline">Hide Timetable</span>
                  </>
                ) : (
                  <>
                    <Eye className="size-3.5 text-[#2563EB]" />
                    <span className="hidden sm:inline">Show Timetable</span>
                  </>
                )}
              </button>
            ) : null}
            <NotificationToggle />
          </div>
        }
        subNav={
          <div
            role="tablist"
            aria-label="Dashboard sections"
            className="flex gap-1.5 overflow-x-auto pb-0.5"
          >
            {tabs.map(({ id, label, icon: Icon, badge }) => {
              const active = activeTab === id
              return (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setActiveTab(id)}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-2 rounded-xl px-3.5 py-2 text-xs font-semibold transition-all",
                    active
                      ? "bg-[#2563EB] text-white shadow-xs"
                      : "border border-[#E2E8F0] bg-[#F7F9FC] text-[#475569] hover:border-[#93C5FD] hover:bg-white hover:text-[#172554]",
                  )}
                >
                  <Icon className="size-3.5" />
                  <span>{label}</span>
                  {badge && badge > 0 ? (
                    <span
                      className={cn(
                        "rounded-full px-1.5 py-0.5 text-[10px] font-bold",
                        active ? "bg-white/20 text-white" : "bg-blue-100 text-[#1D4ED8]",
                      )}
                    >
                      {badge}
                    </span>
                  ) : null}
                </button>
              )
            })}
          </div>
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
                <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-[#CBD5E1] bg-white p-10 text-center">
                  <CalendarDays className="mb-3 size-8 text-[#2563EB]" />
                  <p className="text-sm font-semibold text-[#172554]">Timetable hidden</p>
                  <p className="mt-1 text-xs text-[#64748B]">
                    Click &ldquo;Show Timetable&rdquo; in the top bar anytime to view your weekly schedule.
                  </p>
                </div>
              )}
            </div>

            {/* Right Utility Column (Quick AI Prompts + Calendar Shortcut) */}
            <div className={cn("space-y-4", !isMounted || showTimetable ? "lg:col-span-4" : "lg:col-span-12")}>
              <section className="rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
                <div className="mb-3 flex items-center gap-2">
                  <span className="inline-flex size-7 items-center justify-center rounded-lg bg-[#EFF6FF] text-[#2563EB]">
                    <MessageSquare className="size-3.5" />
                  </span>
                  <h3 className="text-xs font-bold uppercase tracking-wider text-[#172554]">
                    Quick Actions
                  </h3>
                </div>
                <div className="space-y-2">
                  {QUICK_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => handleSelectPrompt(prompt)}
                      className="group flex w-full items-center justify-between gap-2 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3.5 py-2.5 text-left text-xs font-medium text-[#1E293B] transition-all hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
                    >
                      <span>{prompt}</span>
                      <ArrowRight className="size-3.5 shrink-0 text-[#94A3B8] transition-transform group-hover:translate-x-0.5 group-hover:text-[#2563EB]" />
                    </button>
                  ))}
                </div>
              </section>

              <section className="rounded-2xl border border-blue-200/80 bg-[#EFF6FF]/60 p-5">
                <div className="flex items-start gap-3">
                  <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-xl bg-white text-[#2563EB] shadow-2xs ring-1 ring-[#E2E8F0]">
                    <CalendarCheck2 className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <h3 className="text-sm font-semibold text-[#172554]">Google Calendar Sync</h3>
                    <p className="mt-1 text-xs leading-relaxed text-[#64748B]">
                      Keep your timetable and study sessions synced automatically with reminders.
                    </p>
                    <Link
                      href="/settings/calendar"
                      className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8] hover:underline"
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
