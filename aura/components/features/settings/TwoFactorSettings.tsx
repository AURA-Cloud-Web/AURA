"use client"

import { useCallback, useEffect, useState } from "react"
import dynamic from "next/dynamic"
import { useSession } from "next-auth/react"
import { AlertCircle, Copy, Download, Loader2, ShieldCheck } from "lucide-react"

import { TwoFactorCodeForm } from "@/components/features/settings/TwoFactorCodeForm"
import { StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"
import { toastError, toastSuccess } from "@/lib/toast"
import { postTwoFactor } from "@/lib/two-factor-client"

// Only needed by someone setting this up.
const QRCodeSVG = dynamic(() => import("qrcode.react").then((mod) => mod.QRCodeSVG), {
  loading: () => <div className="size-44" />,
})

interface Status {
  available: boolean
  enabled: boolean
  recovery_codes_left: number
}

const buttonClass =
  "inline-flex min-h-10 items-center justify-center gap-2 rounded-xl border border-border bg-card px-4 text-xs font-semibold text-aura-navy hover:border-hover-line hover:bg-accent disabled:opacity-60"

export function TwoFactorSettings() {
  const { update } = useSession()
  const [status, setStatus] = useState<Status | null>(null)
  const [failed, setFailed] = useState(false)
  const [starting, setStarting] = useState(false)
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null)
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null)
  const [turningOff, setTurningOff] = useState(false)

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/settings/two-factor", { cache: "no-store" })
      if (!res.ok) throw new Error()
      setStatus((await res.json()) as Status)
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load()
  }, [load])

  const start = async () => {
    setStarting(true)
    const result = await postTwoFactor<{ secret: string; uri: string }>("/api/settings/two-factor/setup")
    setStarting(false)
    if (result.ok) setSetup(result.body)
    else toastError(result.error)
  }

  const enable = async (code: string) => {
    const result = await postTwoFactor<{ recovery_codes: string[]; ticket: string }>(
      "/api/settings/two-factor/enable", { code })
    if (!result.ok) return result.error
    // This session has just shown a code, so it isn't asked for another.
    await update({ twoFactorTicket: result.body.ticket })
    setSetup(null)
    setRecoveryCodes(result.body.recovery_codes)
    toastSuccess("Two-factor login is on")
    void load()
    return null
  }

  const disable = async (code: string) => {
    const result = await postTwoFactor("/api/settings/two-factor/disable", { code })
    if (!result.ok) return result.error
    setTurningOff(false)
    setRecoveryCodes(null)
    toastSuccess("Two-factor login is off")
    void load()
    return null
  }

  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toastSuccess(`${what} copied`)
    } catch {
      toastError("Could not copy. Select the text instead.")
    }
  }

  const download = () => {
    const text = `AURA recovery codes\nEach one signs you in once if you can't open your authenticator app.\n\n${recoveryCodes?.join("\n")}\n`
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }))
    const link = document.createElement("a")
    link.href = url
    link.download = "aura-recovery-codes.txt"
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <SurfaceCard padding="lg" className="space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-base font-bold text-aura-navy">
            <ShieldCheck className="size-4 text-aura-cobalt" />
            Two-factor login
          </h2>
          <p className="mt-1 text-sm leading-relaxed text-aura-slate">
            After Google, AURA also asks for a 6-digit code from an app on your phone, such as Google Authenticator or
            Microsoft Authenticator. Someone who gets into your Google account still can&apos;t open AURA.
          </p>
        </div>
        {status ? (
          <StatusPill tone={status.enabled ? "success" : "neutral"}>{status.enabled ? "On" : "Off"}</StatusPill>
        ) : null}
      </div>

      {failed ? (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-destructive">
          <span>Could not load your two-factor settings.</span>
          <button type="button" onClick={() => void load()} className="font-semibold underline">Retry</button>
        </div>
      ) : !status ? (
        <div role="status" className="grid h-20 place-items-center">
          <Loader2 className="size-5 animate-spin text-aura-cobalt" />
          <span className="sr-only">Loading…</span>
        </div>
      ) : null}

      {recoveryCodes ? (
        <div className="space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-4">
          <p className="flex items-start gap-2 text-sm font-medium text-amber-800">
            <AlertCircle className="mt-0.5 size-4 shrink-0" />
            Save these recovery codes now. They are shown once. Each signs you in one time if you lose your phone.
          </p>
          <ul className="grid grid-cols-2 gap-x-6 gap-y-1 font-mono text-sm text-aura-navy">
            {recoveryCodes.map((code) => <li key={code}>{code}</li>)}
          </ul>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => void copy(recoveryCodes.join("\n"), "Recovery codes")} className={buttonClass}>
              <Copy className="size-3.5" /> Copy
            </button>
            <button type="button" onClick={download} className={buttonClass}>
              <Download className="size-3.5" /> Download
            </button>
            <button type="button" onClick={() => setRecoveryCodes(null)} className={buttonClass}>I saved them</button>
          </div>
        </div>
      ) : null}

      {status && !status.enabled && !setup ? (
        status.available ? (
          <button type="button" onClick={() => void start()} disabled={starting}
            className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-primary px-5 text-sm font-semibold text-primary-foreground hover:bg-action-hover disabled:opacity-60">
            {starting ? <Loader2 className="size-4 animate-spin" /> : null}
            Set up two-factor login
          </button>
        ) : (
          <p className="rounded-xl border border-border bg-aura-surface-subtle px-4 py-3 text-sm text-aura-slate">
            Two-factor login isn&apos;t available on this server yet.
          </p>
        )
      ) : null}

      {setup ? (
        <div className="grid gap-6 sm:grid-cols-[auto_1fr]">
          <div className="space-y-2">
            {/* Scanners need dark on light, whatever the theme. */}
            <div className="w-fit rounded-xl border border-border bg-white p-3">
              <QRCodeSVG value={setup.uri} size={176} title="QR code for your authenticator app" />
            </div>
            <a href={setup.uri} className="block text-xs font-medium text-aura-cobalt hover:underline sm:hidden">
              Open in the app on this phone
            </a>
          </div>
          <div className="space-y-4">
            <ol className="list-decimal space-y-1.5 pl-4 text-sm text-aura-slate">
              <li>Open your authenticator app and scan the QR code.</li>
              <li>Enter the 6-digit code it shows.</li>
            </ol>
            <div className="text-xs text-aura-slate">
              Can&apos;t scan it? Type this key into the app:
              <button type="button" onClick={() => void copy(setup.secret, "Key")} title="Copy the key"
                className="mt-1 block break-all text-left font-mono text-aura-navy hover:underline">
                {setup.secret.match(/.{1,4}/g)?.join(" ")}
              </button>
            </div>
            <TwoFactorCodeForm action="Turn on" recovery={false} onSubmit={enable} />
            <button type="button" onClick={() => setSetup(null)} className="w-full text-center text-xs text-aura-slate hover:underline">
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {status?.enabled && !recoveryCodes ? (
        <div className="space-y-4">
          <p className="text-sm text-aura-slate">
            {status.recovery_codes_left} unused recovery {status.recovery_codes_left === 1 ? "code" : "codes"} left.
            {status.recovery_codes_left < 3 ? " To get new ones, turn two-factor login off and on again." : ""}
          </p>
          {turningOff ? (
            <div className="max-w-sm space-y-2">
              <TwoFactorCodeForm action="Turn off" autoFocus onSubmit={disable} />
              <button type="button" onClick={() => setTurningOff(false)} className="w-full text-center text-xs text-aura-slate hover:underline">
                Cancel
              </button>
            </div>
          ) : (
            <button type="button" onClick={() => setTurningOff(true)} className={buttonClass}>Turn off</button>
          )}
        </div>
      ) : null}
    </SurfaceCard>
  )
}
