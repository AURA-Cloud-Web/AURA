"use client"

import { Bell, BellOff, BellRing, Loader2 } from "lucide-react"
import { usePushNotifications } from "@/hooks/use-push-notifications"

export function NotificationToggle() {
  const { status, pending, subscribe, unsubscribe } = usePushNotifications()

  if (status === "unsupported") return null

  if (pending === "subscribe") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#dce6f7] bg-white px-3 py-1.5 text-[11px] text-[#566a8f]">
        <Loader2 className="size-3 animate-spin" /> Enabling…
      </span>
    )
  }

  if (pending === "unsubscribe") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#dce6f7] bg-white px-3 py-1.5 text-[11px] text-[#566a8f]">
        <Loader2 className="size-3 animate-spin" /> Turning off…
      </span>
    )
  }

  if (status === "loading") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#dce6f7] bg-white px-3 py-1.5 text-[11px] text-[#566a8f]">
        <Loader2 className="size-3 animate-spin" /> Checking notifications…
      </span>
    )
  }

  if (status === "denied") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#dce6f7] bg-white px-3 py-1.5 text-[11px] text-[#566a8f]">
        <BellOff className="size-3" /> Notifications blocked in browser settings
      </span>
    )
  }

  if (status === "subscribed") {
    return (
      <button
        type="button"
        onClick={unsubscribe}
        disabled={pending !== null}
        className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-[11px] font-medium text-emerald-700 transition-colors hover:bg-emerald-50 disabled:opacity-50"
      >
        <BellRing className="size-3" /> Reminders on
      </button>
    )
  }

  return (
    <button
      type="button"
      onClick={subscribe}
      disabled={pending !== null}
      className="inline-flex items-center gap-1.5 rounded-full border border-[#dce6f7] bg-white px-3 py-1.5 text-[11px] font-medium text-[#243656] transition-colors hover:border-blue-300 hover:text-[#2563eb] disabled:opacity-50"
    >
      <Bell className="size-3" /> Remind me before events
    </button>
  )
}
