"use client"

import { Bell, BellOff, BellRing, Loader2 } from "lucide-react"
import { usePushNotifications } from "@/hooks/use-push-notifications"

export function NotificationToggle() {
  const { status, pending, subscribe, unsubscribe } = usePushNotifications()

  if (status === "unsupported") return null

  if (pending === "subscribe") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-theme-gray-light bg-theme-gray/60 px-3 py-1.5 text-[11px] text-neutral-400">
        <Loader2 className="size-3 animate-spin" /> Enabling…
      </span>
    )
  }

  if (pending === "unsubscribe") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-theme-gray-light bg-theme-gray/60 px-3 py-1.5 text-[11px] text-neutral-400">
        <Loader2 className="size-3 animate-spin" /> Turning off…
      </span>
    )
  }

  if (status === "loading") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-theme-gray-light bg-theme-gray/60 px-3 py-1.5 text-[11px] text-neutral-400">
        <Loader2 className="size-3 animate-spin" /> Checking notifications…
      </span>
    )
  }

  if (status === "denied") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-theme-gray-light bg-theme-gray/60 px-3 py-1.5 text-[11px] text-neutral-500">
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
        className="inline-flex items-center gap-1.5 rounded-full border border-green-500/20 bg-green-500/10 px-3 py-1.5 text-[11px] font-medium text-green-400 transition-colors hover:bg-green-500/20 disabled:opacity-50"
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
      className="inline-flex items-center gap-1.5 rounded-full border border-theme-gray-light bg-theme-gray/60 px-3 py-1.5 text-[11px] font-medium text-neutral-300 transition-colors hover:border-theme-yellow/40 hover:text-theme-yellow disabled:opacity-50"
    >
      <Bell className="size-3" /> Remind me before events
    </button>
  )
}
