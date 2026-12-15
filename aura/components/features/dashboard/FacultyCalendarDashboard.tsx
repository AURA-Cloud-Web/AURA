"use client"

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
import { cn } from "@/lib/utils"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { KpiTile } from "@/components/ui/aura-primitives"
import { useTimetable, type TimetableSlot } from "@/hooks/use-timetable"
import { NotificationToggle } from "./NotificationToggle"
import { BookingsDashboardPanel } from "./BookingsDashboardPanel"
import { SharedEventsPanel } from "./SharedEventsPanel"
import { FacultyAvailabilityPanel } from "@/components/features/settings/FacultyAvailabilityPanel"

interface FacultyCalendarDashboardProps {
  userName: string
  departmentName?: string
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
    { id: "schedule" as const, label: "Teaching Schedule", icon: Calendar },
    { id: "appointments" as const, label: "Appointments & Requests", icon: CalendarCheck },
    { id: "availability" as const, label: "Office Hours & Availability", icon: CalendarClock },
    { id: "events" as const, label: "Campus Events", icon: Sparkles },
  ]

  return (
    <WorkspaceShell
      section="dashboard"
      title={`Welcome back, Prof. ${userName}!`}
      subtitle={`Faculty${departmentName ? ` · ${departmentName}` : ""}`}
      headerActions={
        <div className="flex items-center gap-2">
          <NotificationToggle />
          <Link
            href="/settings/calendar"
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-1.5 text-xs font-semibold text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
          >
            <Settings className="size-3.5 text-[#2563EB]" />
            <span className="hidden sm:inline">Calendar Settings</span>
          </Link>
        </div>
      }
      subNav={
        <div
          role="tablist"
          aria-label="Faculty dashboard sections"
          className="flex gap-1.5 overflow-x-auto pb-0.5"
        >
          {tabs.map(({ id, label, icon: Icon }) => {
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
                {label}
              </button>
            )
          })}
        </div>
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
            <div className="rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] lg:col-span-8">
              <div className="mb-4 flex items-center justify-between gap-2">
                <h3 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[#172554]">
                  <Calendar className="size-4 text-[#2563EB]" />
                  Weekly Teaching Schedule
                </h3>
                {refreshing ? (
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#64748B]">
                    <Loader2 className="size-3 animate-spin text-[#2563EB]" /> Updating…
                  </span>
                ) : null}
              </div>

              {error && hasLoadedOnce ? (
                <div role="alert" className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-[#DC2626]">
                  <span>{error}</span>
                  <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2">
                    Retry
                  </button>
                </div>
              ) : null}

              {loading && !hasLoadedOnce ? (
                <div className="flex items-center justify-center gap-2 py-10 text-xs text-[#64748B]">
                  <Loader2 className="size-4 animate-spin text-[#2563EB]" /> Loading teaching schedule…
                </div>
              ) : error && !hasLoadedOnce ? (
                <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-[#DC2626]">
                  {error}
                  <button type="button" onClick={() => void refetch()} className="ml-2 font-semibold underline underline-offset-2">
                    Retry
                  </button>
                </div>
              ) : grouped.length === 0 ? (
                <p className="py-8 text-center text-xs text-[#64748B]">
                  No linked classes found in your teaching timetable yet.
                </p>
              ) : (
                <div className="chat-v2-scroll space-y-4 lg:max-h-[calc(100dvh-23rem)] lg:overflow-y-auto lg:pr-1">
                  {grouped.map(([dayNum, slots]) => (
                    <div key={slots[0].day}>
                      <div className="mb-2 flex items-center gap-2">
                        <h4 className="text-[11px] font-bold uppercase tracking-wider text-[#64748B]">
                          {slots[0].day}
                        </h4>
                        {dayNum === todayIdx ? (
                          <span className="rounded-full bg-[#EFF6FF] px-2 py-0.5 text-[10px] font-semibold text-[#1D4ED8]">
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
                              className="rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] p-3.5 text-xs transition-colors hover:border-[#93C5FD] hover:bg-white"
                            >
                              <div className="flex items-center justify-between text-[#64748B]">
                                <span className="inline-flex items-center gap-1 font-medium">
                                  <Clock className="size-3 text-[#2563EB]" /> {slot.start_time} – {slot.end_time}
                                </span>
                                <span className="rounded-full border border-blue-200 bg-[#EFF6FF] px-2 py-0.5 text-[10px] font-semibold capitalize text-[#1D4ED8]">
                                  {slot.session_type}
                                </span>
                              </div>
                              <p className="mt-1.5 text-sm font-semibold text-[#172554]">
                                {slot.course_name} {slot.course_code ? `(${slot.course_code})` : ""}
                              </p>
                              {slot.room ? (
                                <p className="mt-1 flex items-center gap-1 text-[#64748B]">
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
                      onClick={() => onSelectPrompt(prompt)}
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
                    <CalendarClock className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <h3 className="text-sm font-semibold text-[#172554]">Office Hours &amp; Rules</h3>
                    <p className="mt-1 text-xs leading-relaxed text-[#64748B]">
                      Update weekly consultation slots and student booking buffers anytime.
                    </p>
                    <button
                      type="button"
                      onClick={() => setActiveTab("availability")}
                      className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8] hover:underline"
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
