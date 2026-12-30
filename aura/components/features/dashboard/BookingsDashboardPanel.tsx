"use client"

import { useState } from "react"
import Link from "next/link"
import { CalendarCheck, CalendarPlus, Headset, Users, X } from "lucide-react"
import { EmptyState, ErrorNotice, FilterChips, PageHeading } from "@/components/ui/aura-primitives"
import { Button, buttonVariants } from "@/components/ui/button"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { humanize } from "@/lib/labels"
import { LoadMore } from "@/components/ui/load-more"
import { useCalendarBookings } from "@/hooks/use-calendar-bookings"
import { BookingProposalForm } from "./BookingProposalForm"
import { GroupMeetingSchedulerModal } from "./GroupMeetingSchedulerModal"
import { BookingCardItem } from "./BookingCardItem"

export function BookingsDashboardPanel({
  enabled = true,
  isFaculty = false,
  bookingsState,
}: {
  enabled?: boolean
  isFaculty?: boolean
  bookingsState?: ReturnType<typeof useCalendarBookings>
}) {
  const [statusFilter, setStatusFilter] = useState("ALL")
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
  const statuses = [...new Set(bookings.map((b) => b.status.toUpperCase()))]
  // The last booking with a status can leave the list while that status is chosen.
  const shownStatus = statuses.includes(statusFilter) ? statusFilter : "ALL"
  const filteredBookings =
    shownStatus === "ALL" ? bookings : bookings.filter((b) => b.status.toUpperCase() === shownStatus)

  return (
    <div className="space-y-6">
      <PageHeading
        title={isFaculty ? "Appointments and requests" : "Meetings"}
        description={
          isFaculty
            ? "Students' requests to meet you, and your own meetings."
            : "Ask a professor for a time, or find one that suits your whole group."
        }
        refreshing={refreshing}
      >
        <Link href="/book" className={buttonVariants({ variant: "outline" })}>
          <Headset aria-hidden="true" /> Book by chat
        </Link>
        <Button variant={isFaculty ? "default" : "outline"} onClick={() => setActiveComposer((v) => (v === "group" ? "none" : "group"))}>
          <Users aria-hidden="true" /> Group meeting
        </Button>
        {!isFaculty ? (
          <Button className="max-sm:order-first max-sm:basis-full" onClick={() => setActiveComposer((v) => (v === "appointment" ? "none" : "appointment"))}>
            <CalendarPlus aria-hidden="true" /> Book a professor
          </Button>
        ) : null}
      </PageHeading>

      {error ? <ErrorNotice onRetry={() => void refetch()}>{error}</ErrorNotice> : null}

      {unreadNotifications.length > 0 ? (
        <section aria-label="Booking updates" className="divide-y divide-blue-200 rounded-2xl bg-accent">
          {unreadNotifications.map((notif) => (
            <div key={notif.notification_id} className="flex items-start gap-3 py-3 pl-4 pr-2 text-sm">
              <div className="min-w-0 flex-1 py-1">
                <p className="font-semibold text-foreground">{notif.title}</p>
                <p className="mt-0.5 text-aura-navy-soft">{notif.body}</p>
              </div>
              <Button
                variant="ghost"
                size="icon"
                aria-label={`Dismiss ${notif.title}`}
                onClick={() => void markNotificationRead(notif.notification_id)}
              >
                <X aria-hidden="true" />
              </Button>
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
        <FilterChips
          label="Show"
          value={shownStatus}
          onChange={setStatusFilter}
          options={[{ value: "ALL", label: "All" }, ...statuses.map((value) => ({ value, label: humanize(value) }))]}
        />

        {loading && !hasLoadedOnce ? (
          <CardsSkeleton label="Loading appointments…" cardClassName="h-40" />
        ) : filteredBookings.length === 0 ? (
          <EmptyState icon={CalendarCheck} title="No meetings yet">
            {isFaculty
              ? "When a student asks to meet you, the request appears here for you to confirm."
              : "Book a professor or plan a group meeting, and it appears here with its status."}
          </EmptyState>
        ) : (
          <div className="divide-y divide-border rounded-2xl border border-border bg-card">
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
