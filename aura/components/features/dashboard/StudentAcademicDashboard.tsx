"use client"

import dynamic from "next/dynamic"
import { useState, useEffect } from "react"
import { useRouter } from "next/navigation"
import { CalendarCheck, CalendarDays, Eye, EyeOff, Sparkles, Target } from "lucide-react"
import { AskAura } from "@/components/features/dashboard/AskAura"
import { DashboardTabs } from "@/components/features/dashboard/DashboardTabs"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { TimetableCard } from "@/components/features/dashboard/TimetableCard"
import { InstallPromptBanner } from "@/components/features/chat-ui/InstallPromptBanner"
import { NotificationToggle } from "@/components/features/dashboard/NotificationToggle"
import { useUrlTab } from "@/hooks/use-url-tab"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import { readProfile } from "@/lib/personal-profile"
import { loadWhenShown } from "@/lib/shown-again"
import { chatStorageKeys } from "@/lib/auth/chat-storage"
import { EmptyState } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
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
  const [activeTab, setActiveTab] = useUrlTab(["timetable", "goals", "appointments", "events"] as const)
  const [showTimetable, setShowTimetable] = useState(true)
  const [isMounted, setIsMounted] = useState(false)
  const [preferredName, setPreferredName] = useState(userName)
  const goalsState = useSchedulingGoals({
    enabled: true,
    streamEvents: activeTab === "goals",
  })
  const { pendingApprovals } = goalsState

  useEffect(() => {
    setIsMounted(true)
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

  // This device may still have the name from before it was changed on another one.
  useEffect(() => loadWhenShown(() => {
    readProfile().then((profile) => { if (profile?.name) setPreferredName(profile.name) }).catch(() => {})
  }), [])

  const handleToggleTimetable = () => {
    const next = !showTimetable
    setShowTimetable(next)
    localStorage.setItem("aura_dashboard_show_timetable", next.toString())
  }

  const handleSelectPrompt = (text: string) => {
    router.push(`/?prompt=${encodeURIComponent(text)}`)
  }

  const timetableShown = !isMounted || showTimetable

  const tabs = [
    { id: "timetable" as const, label: "Timetable", shortLabel: "Timetable", icon: CalendarDays },
    { id: "goals" as const, label: "Goals", shortLabel: "Goals", icon: Target, badge: pendingApprovals.length },
    { id: "appointments" as const, label: "Meetings", shortLabel: "Meetings", icon: CalendarCheck },
    { id: "events" as const, label: "Campus events", shortLabel: "Events", icon: Sparkles },
  ]

  return (
    <>
      <WorkspaceShell
        section="dashboard"
        title={`Hi, ${preferredName}`}
        subtitle={departmentName || "Your classes, meetings and goals"}
        showAdminLink={isAdmin}
        showPulse
        headerActions={<NotificationToggle />}
        subNav={
          <DashboardTabs
            label="Dashboard sections"
            tabs={tabs}
            active={activeTab}
            onSelect={setActiveTab}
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
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_17.5rem] xl:gap-5">
            <div className="min-w-0">
              {timetableShown ? (
                <TimetableCard />
              ) : (
                <EmptyState
                  icon={CalendarDays}
                  title="Timetable hidden"
                  action={<Button onClick={handleToggleTimetable}><Eye aria-hidden="true" /> Show timetable</Button>}
                >
                  Your classes are safe. Show them again whenever you want.
                </EmptyState>
              )}
            </div>
            <aside className="grid content-start gap-4 md:grid-cols-2 xl:grid-cols-1">
              <AskAura prompts={QUICK_PROMPTS} onSelect={handleSelectPrompt} />
              {timetableShown ? (
                <Button variant="ghost" size="sm" onClick={handleToggleTimetable} className="justify-self-start text-quiet">
                  <EyeOff aria-hidden="true" /> Hide timetable
                </Button>
              ) : null}
            </aside>
          </div>
        )}
      </WorkspaceShell>
      <InstallPromptBanner />
    </>
  )
}
