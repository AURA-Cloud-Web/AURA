"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import {
  ArrowLeft,
  ArrowRight,
  Calendar,
  CalendarCheck,
  CalendarClock,
  Clock,
  LayoutDashboard,
  Loader2,
  MapPin,
  Settings,
  Sparkles,
} from "lucide-react"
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
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setActiveTab(tabParam)
    }
  }, [])

  const grouped = data ? groupSlotsByDay(data.timetable) : []

  return (
    <div className="min-h-screen bg-theme-black px-4 py-8 md:px-8">
      <div className="pointer-events-none fixed inset-0 overflow-hidden">
        <div className="absolute inset-0 bg-[linear-gradient(to_right,rgba(255,255,255,0.025)_1px,transparent_1px),linear-gradient(to_bottom,rgba(255,255,255,0.025)_1px,transparent_1px)] bg-[size:24px_24px]" />
        <div className="absolute -left-24 -top-24 size-72 rounded-full bg-theme-red/10 blur-3xl" />
        <div className="absolute -bottom-24 -right-24 size-72 rounded-full bg-theme-yellow/10 blur-3xl" />
      </div>

      <div className="relative mx-auto max-w-3xl">
        <div className="mb-8 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <LayoutDashboard className="size-5 text-theme-yellow" />
            <h1 className="bg-gradient-to-r from-theme-red to-theme-yellow bg-clip-text text-xl font-semibold text-transparent">
              Faculty Dashboard
            </h1>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <NotificationToggle />
            <Link
              href="/settings/calendar"
              className="inline-flex items-center gap-1.5 rounded-xl border border-theme-gray-light bg-theme-gray/60 px-3 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:border-theme-gray-lighter hover:text-neutral-100"
            >
              <Settings className="size-3.5 text-theme-yellow" />
              Calendar Settings
            </Link>
            <Link
              href="/"
              className="inline-flex items-center gap-1.5 rounded-xl border border-theme-gray-light bg-theme-gray/60 px-3 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:border-theme-gray-lighter hover:text-neutral-100"
            >
              <ArrowLeft className="size-3.5" />
              Back to Chat
            </Link>
          </div>
        </div>

        <div className="mb-6 rounded-2xl border border-theme-gray-light bg-theme-gray/40 p-6 backdrop-blur-md">
          <h2 className="bg-gradient-to-r from-theme-red to-theme-yellow bg-clip-text text-xl font-bold text-transparent md:text-2xl">
            Welcome back, Prof. {userName}!
          </h2>
          <p className="mt-1 text-xs text-neutral-400">
            Faculty{departmentName ? ` · ${departmentName}` : ""}
          </p>
        </div>

        <div role="tablist" aria-label="Faculty dashboard sections" className="mb-6 flex flex-wrap border-b border-theme-gray-light">
          {[
            { id: "schedule" as const, label: "Teaching Schedule", icon: Calendar },
            { id: "appointments" as const, label: "Appointments & Requests", icon: CalendarCheck },
            { id: "availability" as const, label: "Office Hours & Availability", icon: CalendarClock },
            { id: "events" as const, label: "Campus Events", icon: Sparkles },
          ].map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={activeTab === id}
              onClick={() => setActiveTab(id)}
              className={`-mb-px flex items-center gap-2 border-b-2 px-4 py-3 text-xs font-semibold transition-colors ${
                activeTab === id
                  ? "border-theme-yellow text-theme-yellow"
                  : "border-transparent text-neutral-400 hover:text-neutral-200"
              }`}
            >
              <Icon className="size-4" />
              {label}
            </button>
          ))}
        </div>

        {activeTab === "appointments" ? (
          <BookingsDashboardPanel enabled={true} isFaculty={true} />
        ) : activeTab === "availability" ? (
          <FacultyAvailabilityPanel enabled={true} />
        ) : activeTab === "events" ? (
          <SharedEventsPanel enabled={true} allowCreateOverride={true} />
        ) : (
          <div className="rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-5">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-neutral-400">
                <Calendar className="size-3.5 text-theme-yellow" />
                Weekly Teaching Schedule
              </h3>
              {refreshing ? (
                <span className="inline-flex items-center gap-1 text-[10px] text-neutral-400">
                  <Loader2 className="size-3 animate-spin" /> Updating…
                </span>
              ) : null}
            </div>
            {error && hasLoadedOnce ? (
              <div role="alert" className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-theme-red/20 bg-theme-red/5 p-3 text-xs text-red-300">
                <span>{error}</span>
                <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2">
                  Retry
                </button>
              </div>
            ) : null}
            {loading && !hasLoadedOnce ? (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-neutral-400">
                <Loader2 className="size-4 animate-spin text-theme-yellow" /> Loading teaching schedule…
              </div>
            ) : error && !hasLoadedOnce ? (
              <div className="rounded-xl border border-theme-red/20 bg-theme-red/5 p-4 text-xs text-theme-red">
                {error}
                <button type="button" onClick={() => void refetch()} className="ml-2 underline underline-offset-2">
                  Retry
                </button>
              </div>
            ) : grouped.length === 0 ? (
              <p className="py-6 text-center text-xs text-neutral-400">
                No linked classes found in your teaching timetable yet.
              </p>
            ) : (
              <div className="space-y-4">
                {grouped.map(([, slots]) => (
                  <div key={slots[0].day}>
                    <h4 className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-neutral-500">
                      {slots[0].day}
                    </h4>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {slots
                        .slice()
                        .sort((a, b) => a.start_time.localeCompare(b.start_time))
                        .map((slot) => (
                          <div key={slot.id} className="rounded-xl border border-theme-gray-light bg-theme-black/30 p-3 text-xs">
                            <div className="flex items-center justify-between text-neutral-400">
                              <span className="inline-flex items-center gap-1">
                                <Clock className="size-3" /> {slot.start_time} – {slot.end_time}
                              </span>
                              <span className="capitalize text-theme-yellow">{slot.session_type}</span>
                            </div>
                            <p className="mt-1 font-semibold text-neutral-100">
                              {slot.course_name} {slot.course_code ? `(${slot.course_code})` : ""}
                            </p>
                            {slot.room ? (
                              <p className="mt-1 flex items-center gap-1 text-neutral-400">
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
        )}

        <div className="mt-8">
          <h3 className="mb-3 text-[10px] font-semibold uppercase tracking-wider text-neutral-500">
            Quick Actions
          </h3>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {QUICK_PROMPTS.map((prompt) => (
              <button
                key={prompt}
                type="button"
                onClick={() => onSelectPrompt(prompt)}
                className="group flex items-center justify-between rounded-xl border border-theme-gray-light bg-theme-gray/60 px-4 py-2.5 text-left text-xs text-neutral-300 transition-all hover:border-theme-gray-lighter hover:bg-theme-gray-light hover:text-neutral-100"
              >
                <span>{prompt}</span>
                <ArrowRight className="size-3.5 text-theme-yellow opacity-0 transition-opacity group-hover:opacity-100" />
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
