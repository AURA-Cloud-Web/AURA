"use client"

import Link from "next/link"
import { useEffect, useState } from "react"
import { CalendarDays, History, KeyRound, LayoutDashboard, X } from "lucide-react"
import { BrandMark } from "@/components/ui/brand-mark"
import { Button, buttonVariants } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"

const seenKey = "aura-guest-welcome-v1"
const benefits = [
  { icon: KeyRound, text: "Ask more questions each day with your own API keys" },
  { icon: LayoutDashboard, text: "See your timetable and get academic help tailored to you" },
  { icon: History, text: "Find past chats and open your dashboard" },
  { icon: CalendarDays, text: "Sync your classes with Google Calendar" },
]

// ChatShell mounts this only once the guest session has hydrated.
export function GuestWelcome() {
  const [open, setOpen] = useState(() => {
    try {
      return localStorage.getItem(seenKey) === null
    } catch {
      // Avoid prompting on every visit if the browser blocks storage.
      return false
    }
  })

  useEffect(() => {
    if (!open) return
    try { localStorage.setItem(seenKey, "1") } catch { /* Guest chat still works. */ }
  }, [open])

  if (!open) return null
  const close = () => setOpen(false)
  return (
    <Dialog label="Get the most out of AURA" onClose={close}
      className="m-auto max-h-[90dvh] w-[min(92vw,28rem)] overflow-y-auto rounded-2xl p-5 shadow-xl sm:p-6">
      <div className="flex items-center justify-between">
        <BrandMark className="size-10" />
        <Button variant="ghost" size="icon" title="Close" aria-label="Close" onClick={close}>
          <X aria-hidden="true" />
        </Button>
      </div>
      <h2 className="mt-4 text-xl font-semibold tracking-tight">Get the most out of AURA</h2>
      <p className="mt-2 text-sm leading-relaxed text-aura-slate">
        Sign in with your DAU account for a more personal experience.
      </p>
      <ul className="my-5 space-y-3 text-sm leading-5">
        {benefits.map(({ icon: Icon, text }) => (
          <li key={text} className="flex items-start gap-3">
            <Icon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-aura-cobalt-hover" />
            {text}
          </li>
        ))}
      </ul>
      <div className="flex flex-col gap-2 sm:flex-row-reverse">
        <Link href="/login" className={buttonVariants()}>Sign in with DAU</Link>
        <Button variant="ghost" onClick={close}>Continue as guest</Button>
      </div>
    </Dialog>
  )
}
