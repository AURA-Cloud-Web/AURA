"use client"

import { Bell, BellOff, BellRing, Loader2 } from "lucide-react"
import { usePushNotifications } from "@/hooks/use-push-notifications"

export function NotificationToggle() {
  const { status, pending, subscribe, unsubscribe } = usePushNotifications()

  if (status === "unsupported") return null

  if (pending === "subscribe") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1.5 text-[11px] text-aura-slate">
        <Loader2 className="size-3 animate-spin" /> Enabling…
      </span>
    )
  }

  if (pending === "unsubscribe") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1.5 text-[11px] text-aura-slate">
        <Loader2 className="size-3 animate-spin" /> Turning off…
      </span>
    )
  }

  if (status === "loading") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1.5 text-[11px] text-aura-slate">
        <Loader2 className="size-3 animate-spin" /> Checking notifications…
      </span>
    )
  }

  if (status === "denied") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1.5 text-[11px] text-aura-slate">
        <BellOff className="size-3" /> <span>Notifications blocked<span className="hidden sm:inline"> in browser settings</span></span>
      </span>
    )
  }

  if (status === "subscribed") {
    return (
      <button
        type="button"
        onClick={unsubscribe}
        disabled={pending !== null}
        title="Class reminders pause on holidays, breaks and exam days"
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
      className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1.5 text-[11px] font-medium text-aura-navy-soft transition-colors hover:border-blue-300 hover:text-aura-cobalt disabled:opacity-50"
    >
      <Bell className="size-3" /> <span>Remind me<span className="hidden sm:inline"> before events</span></span>
    </button>
  )
}
