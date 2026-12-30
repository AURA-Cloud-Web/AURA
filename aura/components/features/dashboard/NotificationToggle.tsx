"use client"

import { Bell, BellOff, BellRing, Loader2 } from "lucide-react"
import { usePushNotifications } from "@/hooks/use-push-notifications"
import { cn } from "@/lib/utils"

/** An icon on a phone, an icon with words from the tablet width up. */
export function NotificationToggle() {
  const { status, pending, subscribe, unsubscribe } = usePushNotifications()

  if (status === "unsupported") return null

  const shape = "inline-flex h-10 min-w-10 shrink-0 items-center justify-center gap-2 rounded-full px-2.5 text-xs font-medium md:h-9 md:rounded-lg md:border md:px-3"
  const words = "max-md:sr-only"

  const waiting =
    pending === "subscribe" ? "Enabling…"
    : pending === "unsubscribe" ? "Turning off…"
    : status === "loading" ? "Checking notifications…"
    : null
  if (waiting) {
    return (
      <span className={cn(shape, "border-border text-quiet")}>
        <Loader2 className="size-4 animate-spin" aria-hidden="true" /> <span className={words}>{waiting}</span>
      </span>
    )
  }

  if (status === "denied") {
    return (
      <span title="Notifications are blocked. Allow them for this site in your browser settings." className={cn(shape, "border-border text-quiet")}>
        <BellOff className="size-4" aria-hidden="true" /> <span className="sr-only">Notifications blocked in browser settings</span>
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
        className={cn(shape, "border-transparent bg-accent text-accent-foreground transition-colors hover:border-hover-line disabled:opacity-50")}
      >
        <BellRing className="size-4" aria-hidden="true" /> <span className={words}>Reminders on</span>
      </button>
    )
  }

  return (
    <button
      type="button"
      onClick={subscribe}
      disabled={pending !== null}
      className={cn(shape, "border-input text-aura-slate transition-colors hover:border-hover-line hover:bg-muted hover:text-foreground disabled:opacity-50")}
    >
      <Bell className="size-4" aria-hidden="true" /> <span className={words}>Remind me before events</span>
    </button>
  )
}
