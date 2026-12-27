"use client"

import dynamic from "next/dynamic"
import { useEffect, useState } from "react"
import Link from "next/link"
import {
  ArrowRight,
  Calendar,
  CalendarCheck,
  CalendarClock,
  Clock,
  Loader2,
  MapPin,
  MessageSquare,
  Settings,
  Sparkles,
} from "lucide-react"

import { CardsSkeleton, RowsSkeleton } from "@/components/ui/skeleton"
import { DashboardTabs } from "@/components/features/dashboard/DashboardTabs"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { KpiTile } from "@/components/ui/aura-primitives"
import { useTimetable, type TimetableSlot } from "@/hooks/use-timetable"
import { NotificationToggle } from "./NotificationToggle"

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

type FacultyTab = "schedule" | "appointments" | "availability" | "events"

const QUICK_PROMPTS = [
  "What is my teaching schedule for today?",
  "List all my advisees and their current semester details",
  "What is the consultancy policy?",
  "How do I apply for a seed grant?",
]

function todayDayOfWeek(): number {
  const istWeekday = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Kolkata",
    weekday: "short",
  }).format(new Date())
  const dayMap: Record<string, number> = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4 }
  return dayMap[istWeekday] ?? 0
}

function currentIstTimeHHMM(): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date())
}

function groupSlotsByDay(slots: TimetableSlot[]) {
  const groups = new Map<number, TimetableSlot[]>()
  for (const slot of slots) {
    const list = groups.get(slot.day_of_week) ?? []
    list.push(slot)
    groups.set(slot.day_of_week, list)
  }
  return [...groups.entries()].sort((a, b) => a[0] - b[0])
}

export function FacultyCalendarDashboard({
  userName,
  departmentName,
  isAdmin = false,
  onSelectPrompt,
}: FacultyCalendarDashboardProps) {
  const [activeTab, setActiveTab] = useState<FacultyTab>("schedule")
  const { data, loading, hasLoadedOnce, refreshing, error, refetch } = useTimetable()

  useEffect(() => {
    if (typeof window === "undefined") return
    const tabParam = new URLSearchParams(window.location.search).get("tab")
    if (
      tabParam === "appointments" ||
      tabParam === "availability" ||
      tabParam === "events" ||
      tabParam === "schedule"
    ) {
      setActiveTab(tabParam)
    }
  }, [])

  const allSlots = data?.timetable ?? []
  const grouped = groupSlotsByDay(allSlots)
  const todayIdx = todayDayOfWeek()
  const todaySlots = allSlots
    .filter((s) => s.day_of_week === todayIdx)
    .slice()
    .sort((a, b) => a.start_time.localeCompare(b.start_time))
  const nextSession = todaySlots.find((s) => s.end_time > currentIstTimeHHMM()) ?? null

  const tabs = [
    { id: "schedule" as const, label: "Teaching Schedule", shortLabel: "Schedule", icon: Calendar },
    { id: "appointments" as const, label: "Appointments & Requests", shortLabel: "Requests", icon: CalendarCheck },
    { id: "availability" as const, label: "Office Hours & Availability", shortLabel: "Hours", icon: CalendarClock },
    { id: "events" as const, label: "Campus Events", shortLabel: "Events", icon: Sparkles },
  ]

  return (
    <WorkspaceShell
      section="dashboard"
      title={`Welcome back, Prof. ${userName}!`}
      showAdminLink={isAdmin}
      subtitle={`Faculty${departmentName ? ` · ${departmentName}` : ""}`}
      headerActions={
        <div className="flex items-center gap-2">
          <NotificationToggle />
          <Link
            href="/settings/calendar"
            aria-label="Calendar Settings"
            className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-3 py-1.5 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
          >
            <Settings className="size-3.5 text-aura-cobalt" />
            <span className="hidden sm:inline">Calendar Settings</span>
          </Link>
        </div>
      }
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
        <div className="space-y-4">
          {/* Faculty Overview Strip */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <KpiTile
              label="Next Session Today"
              value={nextSession ? (nextSession.course_code || nextSession.course_name) : "No more today"}
              detail={
                nextSession
                  ? `${nextSession.start_time}–${nextSession.end_time}${nextSession.room ? ` · ${nextSession.room}` : ""}`
                  : `${todaySlots.length} total today`
              }
              icon={<Clock className="size-4" />}
              tone="blue"
            />
            <KpiTile
              label="Weekly Teaching Load"
              value={`${allSlots.length} ${allSlots.length === 1 ? "session" : "sessions"}`}
              detail={`Across ${grouped.length} teaching ${grouped.length === 1 ? "day" : "days"}`}
              icon={<Calendar className="size-4" />}
              tone="neutral"
            />
            <KpiTile
              label="Student Appointments"
              value="Manage requests"
              detail="Review bookings & office hours"
              icon={<CalendarCheck className="size-4" />}
              tone="success"
              onClick={() => setActiveTab("appointments")}
            />
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] lg:col-span-8">
              <div className="mb-4 flex items-center justify-between gap-2">
                <h3 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-aura-navy">
                  <Calendar className="size-4 text-aura-cobalt" />
                  Weekly Teaching Schedule
                </h3>
                {refreshing ? (
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium text-quiet">
                    <Loader2 className="size-3 animate-spin text-aura-cobalt" /> Updating…
                  </span>
                ) : null}
              </div>

              {error && hasLoadedOnce ? (
                <div role="alert" className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
                  <span>{error}</span>
                  <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2">
                    Retry
                  </button>
                </div>
              ) : null}

              {loading && !hasLoadedOnce ? (
                <RowsSkeleton label="Loading teaching schedule…" className="p-0" />
              ) : error && !hasLoadedOnce ? (
                <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-destructive">
                  {error}
                  <button type="button" onClick={() => void refetch()} className="ml-2 font-semibold underline underline-offset-2">
                    Retry
                  </button>
                </div>
              ) : grouped.length === 0 ? (
                <p className="py-8 text-center text-xs text-quiet">
                  No linked classes found in your teaching timetable yet.
                </p>
              ) : (
                <div className="space-y-4">
                  {grouped.map(([dayNum, slots]) => (
                    <div key={slots[0].day}>
                      <div className="mb-2 flex items-center gap-2">
                        <h4 className="text-[11px] font-bold uppercase tracking-wider text-quiet">
                          {slots[0].day}
                        </h4>
                        {dayNum === todayIdx ? (
                          <span className="rounded-full bg-accent px-2 py-0.5 text-[10px] font-semibold text-aura-cobalt-hover">
                            Today
                          </span>
                        ) : null}
                      </div>
                      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                        {slots
                          .slice()
                          .sort((a, b) => a.start_time.localeCompare(b.start_time))
                          .map((slot) => (
                            <div
                              key={slot.id}
                              className="rounded-xl border border-border bg-aura-surface-subtle p-3.5 text-xs transition-colors hover:border-hover-line hover:bg-card"
                            >
                              <div className="flex items-center justify-between text-quiet">
                                <span className="inline-flex items-center gap-1 font-medium">
                                  <Clock className="size-3 text-aura-cobalt" /> {slot.start_time} – {slot.end_time}
                                </span>
                                <span className="rounded-full border border-blue-200 bg-accent px-2 py-0.5 text-[10px] font-semibold capitalize text-aura-cobalt-hover">
                                  {slot.session_type}
                                </span>
                              </div>
                              <p className="mt-1.5 text-sm font-semibold text-aura-navy">
                                {slot.course_name} {slot.course_code ? `(${slot.course_code})` : ""}
                              </p>
                              {slot.room ? (
                                <p className="mt-1 flex items-center gap-1 text-quiet">
                                  <MapPin className="size-3" /> {slot.room}
                                </p>
                              ) : null}
                            </div>
                          ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="space-y-4 lg:col-span-4">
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
                      onClick={() => onSelectPrompt(prompt)}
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
                    <CalendarClock className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <h3 className="text-sm font-semibold text-aura-navy">Office Hours &amp; Rules</h3>
                    <p className="mt-1 text-xs leading-relaxed text-quiet">
                      Update weekly consultation slots and student booking buffers anytime.
                    </p>
                    <button
                      type="button"
                      onClick={() => setActiveTab("availability")}
                      className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-aura-cobalt hover:text-aura-cobalt-hover hover:underline"
                    >
                      Edit Availability <ArrowRight className="size-3.5" />
                    </button>
                  </div>
                </div>
              </section>
            </div>
          </div>
        </div>
      )}
    </WorkspaceShell>
  )
}
