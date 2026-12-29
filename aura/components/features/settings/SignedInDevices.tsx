"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { useSession } from "next-auth/react"
import { Laptop, Loader2, LogOut, Smartphone } from "lucide-react"

import { StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"
import { toastError, toastSuccess } from "@/lib/toast"

interface Device {
  id: string
  device: string
  current: boolean
  signed_in_at: string
  last_seen_at: string
}

const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })

function lastUsed(iso: string) {
  const hours = Math.floor((Date.now() - new Date(iso).getTime()) / 3_600_000)
  if (hours < 2) return "used in the last 2 hours"
  if (hours < 24) return `used ${hours} hours ago`
  return `last used ${day(iso)}`
}

const buttonClass =
  "inline-flex min-h-10 shrink-0 items-center justify-center gap-2 rounded-xl border border-border bg-card px-4 text-xs font-semibold text-aura-navy hover:border-hover-line hover:bg-accent disabled:opacity-60"

export function SignedInDevices() {
  const { update } = useSession()
  const [devices, setDevices] = useState<Device[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const naming = useRef(false)

  const load = useCallback(async () => {
    const read = async () => {
      const res = await fetch("/api/settings/devices", { cache: "no-store" })
      if (!res.ok) throw new Error()
      return (await res.json()) as { devices: Device[]; named: boolean }
    }
    try {
      let answer = await read()
      if (!answer.named && !naming.current) {
        // Signed in before AURA kept this list, so this session has to be added to it first.
        naming.current = true
        await update({ nameSession: true })
        answer = await read()
      }
      setDevices(answer.devices)
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [update])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load()
    // Once. `update` is a new function whenever the session is re-read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const signOut = async (target: Device | "others") => {
    setBusy(target === "others" ? "others" : target.id)
    try {
      const res = await fetch("/api/settings/devices/sign-out", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(target === "others" ? { others: true } : { id: target.id }),
      })
      const answer = await res.json().catch(() => null)
      if (!res.ok) throw new Error(answer?.error)
      setDevices(answer.devices)
      toastSuccess(target === "others" ? "Signed out everywhere else" : `Signed out ${target.device}`)
    } catch (err) {
      toastError((err instanceof Error && err.message) || "Could not sign that device out. Please try again.")
    } finally {
      setBusy(null)
    }
  }

  return (
    <SurfaceCard padding="lg" className="space-y-4">
      <div>
        <h2 className="flex items-center gap-2 text-base font-bold text-aura-navy">
          <Laptop className="size-4 text-aura-cobalt" />
          Where you&apos;re signed in
        </h2>
        <p className="mt-1 text-sm leading-relaxed text-aura-slate">
          Sign out any device you don&apos;t recognise. It loses access within about two minutes, and needs your Google
          account to come back.
        </p>
      </div>

      {failed ? (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-destructive">
          <span>Could not load your devices.</span>
          <button type="button" onClick={() => void load()} className="font-semibold underline">Retry</button>
        </div>
      ) : !devices ? (
        <div role="status" className="grid h-20 place-items-center">
          <Loader2 className="size-5 animate-spin text-aura-cobalt" />
          <span className="sr-only">Loading…</span>
        </div>
      ) : (
        <>
          <ul className="divide-y divide-border">
            {devices.map((item) => {
              const Icon = /Android|iPhone|iPad/.test(item.device) ? Smartphone : Laptop
              return (
                <li key={item.id} className="flex items-center gap-3 py-3">
                  <Icon className="size-5 shrink-0 text-quiet" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-semibold text-aura-navy">{item.device}</p>
                    <p className="text-xs text-aura-slate">
                      Signed in {day(item.signed_in_at)}{item.current ? "" : `, ${lastUsed(item.last_seen_at)}`}
                    </p>
                  </div>
                  {item.current ? (
                    <StatusPill tone="success">This device</StatusPill>
                  ) : (
                    <button type="button" disabled={busy !== null} onClick={() => void signOut(item)}
                      aria-label={`Sign out ${item.device}`} className={buttonClass}>
                      {busy === item.id ? <Loader2 className="size-3.5 animate-spin" /> : <LogOut className="size-3.5" />}
                      Sign out
                    </button>
                  )}
                </li>
              )
            })}
          </ul>
          <button type="button" disabled={busy !== null} onClick={() => void signOut("others")} className={buttonClass}>
            {busy === "others" ? <Loader2 className="size-3.5 animate-spin" /> : null}
            Sign out everywhere else
          </button>
          <p className="text-xs text-aura-slate">
            A device that signed in before AURA kept this list isn&apos;t shown until it signs in again. Signing out
            everywhere else covers it too.
          </p>
        </>
      )}
    </SurfaceCard>
  )
}
