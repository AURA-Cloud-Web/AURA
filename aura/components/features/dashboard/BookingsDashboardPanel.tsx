"use client"

import { useState } from "react"
import Link from "next/link"
import { AlertTriangle, Bell, CalendarPlus, Headset, Loader2, Users, X } from "lucide-react"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { LoadMore } from "@/components/ui/load-more"
import { useCalendarBookings } from "@/hooks/use-calendar-bookings"
import { BookingProposalForm } from "./BookingProposalForm"
import { GroupMeetingSchedulerModal } from "./GroupMeetingSchedulerModal"
import { BookingCardItem } from "./BookingCardItem"

const STATUS_FILTERS = [
  "ALL",
  "PENDING_CONFIRMATION",
  "CONFIRMED",
  "RESCHEDULED",
  "CANCELLED",
] as const

export function BookingsDashboardPanel({
  enabled = true,
  isFaculty = false,
  bookingsState,
}: {
  enabled?: boolean
  isFaculty?: boolean
  bookingsState?: ReturnType<typeof useCalendarBookings>
}) {
  const [statusFilter, setStatusFilter] = useState<(typeof STATUS_FILTERS)[number]>("ALL")
  const [activeComposer, setActiveComposer] = useState<"none" | "appointment" | "group">("none")
  const internal = useCalendarBookings({ enabled: enabled && !bookingsState })
  const {
    bookings,
    notifications,
    loading,
    hasLoadedOnce,
    refreshing,
    submitting,
    busyBookingId,
    error,
    refetch,
    hasMore,
    loadingMore,
    loadMore,
    searchDirectory,
    fetchFacultyAvailability,
    findCommonSlots,
    createBooking,
    runBookingAction,
    markNotificationRead,
    fetchAuditLog,
  } = bookingsState ?? internal

  const unreadNotifications = notifications.filter((n) => !n.read_at)
  const filteredBookings =
    statusFilter === "ALL"
      ? bookings
      : bookings.filter((b) => b.status.toUpperCase() === statusFilter)

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card p-4">
        <div>
          <h2 className="text-sm font-bold text-foreground">
            {isFaculty ? "Appointments & Student Requests" : "Faculty Appointments & Meetings"}
          </h2>
          <p className="mt-0.5 text-xs text-aura-slate">
            Propose faculty meetings, find common group free slots, and manage confirmations or reschedules.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {refreshing ? (
            <span className="inline-flex items-center gap-1 text-[10px] text-aura-slate">
              <Loader2 className="size-3 animate-spin" /> Updating…
            </span>
          ) : null}
          {!isFaculty ? (
            <button
              type="button"
              onClick={() => setActiveComposer((v) => (v === "appointment" ? "none" : "appointment"))}
              className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-3.5 py-2 text-xs font-bold text-primary-foreground hover:bg-action-hover hover:opacity-90"
            >
              <CalendarPlus className="size-3.5" />
              Book Faculty Appointment
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => setActiveComposer((v) => (v === "group" ? "none" : "group"))}
            className="inline-flex items-center gap-1.5 rounded-xl border border-aura-sky/40 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-700 hover:bg-aura-sky/20"
          >
            <Users className="size-3.5" />
            Schedule Group Meeting
          </button>
          <Link
            href="/book"
            className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-3.5 py-2 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
          >
            <Headset className="size-3.5" />
            Do It by Chat
          </Link>
        </div>
      </div>

      {error ? (
        <div role="alert" className="flex items-start justify-between gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2 hover:text-foreground">
            Retry
          </button>
        </div>
      ) : null}

      {unreadNotifications.length > 0 ? (
        <section aria-label="Booking notifications" className="space-y-2">
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-aura-slate">
            <Bell className="size-3.5 text-aura-cobalt" />
            Booking Updates ({unreadNotifications.length})
          </h3>
          {unreadNotifications.map((notif) => (
            <div key={notif.notification_id} className="flex items-start justify-between gap-3 rounded-xl border border-blue-200 bg-aura-surface-subtle p-3 text-xs">
              <div className="min-w-0 flex-1">
                <p className="font-semibold text-foreground">{notif.title}</p>
                <p className="mt-0.5 text-aura-navy-soft">{notif.body}</p>
              </div>
              <button
                type="button"
                aria-label={`Dismiss ${notif.title}`}
                onClick={() => void markNotificationRead(notif.notification_id)}
                className="rounded-lg p-1 text-aura-slate hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            </div>
          ))}
        </section>
      ) : null}

      {activeComposer === "appointment" ? (
        <BookingProposalForm
          submitting={submitting}
          onSearchDirectory={searchDirectory}
          onFetchAvailability={fetchFacultyAvailability}
          onSubmitBooking={createBooking}
          onClose={() => setActiveComposer("none")}
        />
      ) : null}

      {activeComposer === "group" ? (
        <GroupMeetingSchedulerModal
          submitting={submitting}
          onSearchDirectory={searchDirectory}
          onFindCommonSlots={findCommonSlots}
          onCreateGroupMeeting={createBooking}
          onClose={() => setActiveComposer("none")}
        />
      ) : null}

      <section aria-label="Appointments list" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-aura-slate">
            Bookings ({filteredBookings.length}{hasMore ? "+" : ""})
          </h3>
          <div className="flex flex-wrap gap-1.5">
            {STATUS_FILTERS.map((status) => (
              <button
                key={status}
                type="button"
                onClick={() => setStatusFilter(status)}
                className={cn(
                  "rounded-full border px-2.5 py-0.5 text-[10px] font-semibold transition-colors",
                  statusFilter === status
                    ? "border-blue-300 bg-accent text-aura-cobalt"
                    : "border-border bg-aura-surface-subtle text-aura-slate hover:text-foreground",
                )}
              >
                {status.replace(/_/g, " ")}
              </button>
            ))}
          </div>
        </div>

        {loading && !hasLoadedOnce ? (
          <CardsSkeleton label="Loading appointments…" cardClassName="h-40" />
        ) : filteredBookings.length === 0 ? (
          <div className="rounded-2xl border border-border bg-card p-6 text-center text-xs text-aura-slate">
            No bookings match this filter yet. Start a booking above or ask AURA in chat.
          </div>
        ) : (
          <div className="space-y-3">
            {filteredBookings.map((booking) => (
              <BookingCardItem
                key={booking.booking_id}
                booking={booking}
                busy={busyBookingId === booking.booking_id}
                onAction={runBookingAction}
                onLoadAudit={fetchAuditLog}
              />
            ))}
          </div>
        )}
        {hasMore ? (
          <LoadMore loading={loadingMore} onClick={() => void loadMore()} />
        ) : null}
      </section>
    </div>
  )
}
