"use client"

import React, { useState, useEffect, useRef } from "react"
import { WifiOff, RotateCw, Home } from "lucide-react"
import Link from "next/link"

export default function OfflinePage() {
  const [checking, setChecking] = useState(false)
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current)
    }
  }, [])

  const handleRetry = () => {
    setChecking(true)
    if (retryTimerRef.current) clearTimeout(retryTimerRef.current)
    retryTimerRef.current = setTimeout(() => {
      setChecking(false)
      if (typeof window !== "undefined" && window.navigator.onLine) {
        window.location.href = "/"
      }
    }, 800)
  }

  return (
    <div className="flex min-h-[100dvh] flex-col items-center justify-center bg-[#f5f8ff] px-4 text-[#0b1b3b]">
      <div className="w-full max-w-md rounded-2xl border border-[#dce6f7] bg-white p-8 text-center shadow-[0_14px_40px_-16px_rgba(11,27,59,0.14)]">
        <div className="mx-auto mb-5 flex size-16 items-center justify-center rounded-2xl bg-red-50 text-red-600 ring-1 ring-red-200">
          <WifiOff className="size-8" />
        </div>

        <h1 className="mb-2 text-2xl font-bold tracking-tight text-[#0b1b3b]">
          You are offline
        </h1>

        <p className="mb-7 text-sm leading-relaxed text-[#566a8f]">
          It looks like your internet connection is unavailable. AURA requires an
          active connection to search the university knowledge base.
        </p>

        <div className="flex flex-col gap-2.5">
          <button
            type="button"
            onClick={handleRetry}
            disabled={checking}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#2563eb] px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-[#1d4ed8] disabled:opacity-50"
          >
            <RotateCw className={`size-4 ${checking ? "animate-spin" : ""}`} />
            {checking ? "Checking connection..." : "Retry Connection"}
          </button>

          <Link
            href="/"
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-4 py-2.5 text-sm font-semibold text-[#243656] transition-colors hover:bg-[#eff6ff] hover:text-[#1d4ed8]"
          >
            <Home className="size-4" />
            Go to Home
          </Link>
        </div>
      </div>
    </div>
  )
}
