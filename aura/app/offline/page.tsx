"use client"

import React, { useState, useEffect, useRef } from "react"
import { WifiOff, RotateCw, Home } from "lucide-react"
import Link from "next/link"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"

// A service worker fallback retains the original request URL.
function resume() {
  if (window.location.pathname === "/offline") window.location.replace("/")
  else window.location.reload()
}

export default function OfflinePage() {
  const [checking, setChecking] = useState(false)
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    window.addEventListener("online", resume)
    return () => {
      window.removeEventListener("online", resume)
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current)
    }
  }, [])

  const handleRetry = () => {
    setChecking(true)
    if (retryTimerRef.current) clearTimeout(retryTimerRef.current)
    retryTimerRef.current = setTimeout(() => {
      setChecking(false)
      if (window.navigator.onLine) resume()
    }, 800)
  }

  return (
    <main id="main-content" className="flex min-h-[100dvh] flex-col items-center justify-center bg-aura-canvas px-4 py-16 text-foreground">
      <div className="absolute inset-x-3 top-3 flex items-center justify-between">
        <BrandMark className="size-9" />
        <ThemeToggle />
      </div>
      <div className="w-full max-w-md rounded-2xl border border-border bg-card p-8 text-center shadow-[0_14px_40px_-16px_rgba(11,27,59,0.14)]">
        <div className="mx-auto mb-5 flex size-16 items-center justify-center rounded-2xl bg-red-50 text-destructive ring-1 ring-red-200">
          <WifiOff className="size-8" />
        </div>

        <h1 className="mb-2 text-2xl font-bold tracking-tight text-foreground">
          You are offline
        </h1>

        <p className="mb-7 text-sm leading-relaxed text-aura-slate">
          It looks like your internet connection is unavailable. AURA requires an
          active connection to search the university knowledge base.
        </p>

        <div className="flex flex-col gap-2.5">
          <button
            type="button"
            onClick={handleRetry}
            disabled={checking}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover disabled:opacity-50"
          >
            <RotateCw className={`size-4 ${checking ? "animate-spin" : ""}`} />
            {checking ? "Checking connection…" : "Retry Connection"}
          </button>

          <Link
            href="/"
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-border bg-aura-surface-subtle px-4 py-2.5 text-sm font-semibold text-aura-navy-soft transition-colors hover:bg-accent hover:text-aura-cobalt-hover"
          >
            <Home className="size-4" />
            Go to Home
          </Link>
        </div>
      </div>
    </main>
  )
}
