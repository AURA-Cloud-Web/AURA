"use client"

import dynamic from "next/dynamic"
import Link from "next/link"
import { Calendar, CalendarCheck, CalendarClock, Sparkles } from "lucide-react"

import { CardsSkeleton, RowsSkeleton } from "@/components/ui/skeleton"
import { DashboardTabs } from "@/components/features/dashboard/DashboardTabs"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { EmptyState, ErrorNotice, Updating } from "@/components/ui/aura-primitives"
import { Button, buttonVariants } from "@/components/ui/button"
import { useUrlTab } from "@/hooks/use-url-tab"
import { useTimetable } from "@/hooks/use-timetable"
import { AskAura } from "./AskAura"
import { NotificationToggle } from "./NotificationToggle"
import { TodayStrip } from "./TodayStrip"
import { WeekSchedule } from "./WeekSchedule"

// The schedule is what opens first. The other tabs load when they are opened.
const loading = () => <CardsSkeleton label="Loading…" cardClassName="h-40" />
const BookingsDashboardPanel = dynamic(() => import("./BookingsDashboardPanel").then(m => m.BookingsDashboardPanel), { loading })
const SharedEventsPanel = dynamic(() => import("./SharedEventsPanel").then(m => m.SharedEventsPanel), { loading })
const FacultyAvailabilityPanel = dynamic(() => import("@/components/features/settings/FacultyAvailabilityPanel").then(m => m.FacultyAvailabilityPanel), { loading })

interface FacultyCalendarDashboardProps {
  userName: string
  departmentName?: string
  isAdmin?: boolean
  onSelectPrompt: (text: string) => void
}


const QUICK_PROMPTS = [
  "What is my teaching schedule for today?",
  "List all my advisees and their current semester details",
  "What is the consultancy policy?",
  "How do I apply for a seed grant?",
]

export function FacultyCalendarDashboard({
  userName,
  departmentName,
  isAdmin = false,
  onSelectPrompt,
}: FacultyCalendarDashboardProps) {
  const [activeTab, setActiveTab] = useUrlTab(["schedule", "appointments", "availability", "events"] as const)
  const { data, loading, hasLoadedOnce, refreshing, error, refetch } = useTimetable()

  const slots = data?.timetable ?? []
  const days = new Set(slots.map((slot) => slot.day_of_week)).size

  const tabs = [
    { id: "schedule" as const, label: "Schedule", shortLabel: "Schedule", icon: Calendar },
    { id: "appointments" as const, label: "Requests", shortLabel: "Requests", icon: CalendarCheck },
    { id: "availability" as const, label: "Office hours", shortLabel: "Hours", icon: CalendarClock },
    { id: "events" as const, label: "Campus events", shortLabel: "Events", icon: Sparkles },
  ]

  return (
    <WorkspaceShell
      section="dashboard"
      title={`Hi, Prof. ${userName}`}
      showAdminLink={isAdmin}
      subtitle={departmentName || "Your classes, requests and office hours"}
      headerActions={<NotificationToggle />}
      subNav={
        <DashboardTabs
          label="Faculty dashboard sections"
          tabs={tabs}
          active={activeTab}
          onSelect={setActiveTab}
        />
      }
    >
      {activeTab === "appointments" ? (
        <BookingsDashboardPanel enabled={true} isFaculty={true} />
      ) : activeTab === "availability" ? (
        <FacultyAvailabilityPanel enabled={true} />
      ) : activeTab === "events" ? (
        <SharedEventsPanel enabled={true} allowCreateOverride={true} />
      ) : (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_17.5rem] xl:gap-5">
          <div className="min-w-0 space-y-4">
            {slots.length > 0 ? <TodayStrip slots={slots} noun="session" /> : null}
            <section aria-label="Weekly teaching schedule" className="rounded-2xl border border-border bg-card p-4 sm:p-5">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-semibold tracking-tight text-foreground">Weekly teaching schedule</h2>
                {refreshing ? <Updating /> : slots.length > 0 ? (
                  <p className="text-sm text-quiet">
                    {slots.length} {slots.length === 1 ? "session" : "sessions"} on {days} {days === 1 ? "day" : "days"}
                  </p>
                ) : null}
              </div>

              {error ? <ErrorNotice onRetry={() => void refetch()} className="mb-4">{error}</ErrorNotice> : null}

              {loading && !hasLoadedOnce ? (
                <RowsSkeleton label="Loading teaching schedule…" className="p-0" />
              ) : error && !hasLoadedOnce ? null : slots.length === 0 ? (
                <EmptyState icon={Calendar} title="No classes yet">
                  No linked classes found in your teaching timetable yet.
                </EmptyState>
              ) : (
                <WeekSchedule slots={slots} />
              )}
            </section>
          </div>

          <aside className="grid content-start gap-4 md:grid-cols-2 xl:grid-cols-1">
            <AskAura prompts={QUICK_PROMPTS} onSelect={onSelectPrompt} />
            <section className="rounded-2xl border border-border bg-card p-5">
              <h2 className="text-base font-semibold tracking-tight text-foreground">Office hours</h2>
              <p className="mt-1 text-sm text-aura-slate">Choose when students can ask to meet you.</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <Button variant="outline" size="sm" onClick={() => setActiveTab("availability")}>
                  Set office hours
                </Button>
                <Link href="/settings/calendar" className={buttonVariants({ variant: "ghost", size: "sm" })}>
                  Calendar settings
                </Link>
              </div>
            </section>
          </aside>
        </div>
      )}
    </WorkspaceShell>
  )
}
