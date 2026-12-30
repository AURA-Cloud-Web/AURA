"use client"

import React, { useState, useEffect, useRef } from "react"
import Link from "next/link"
import { Button, buttonVariants } from "@/components/ui/button"
import { PageMessage } from "@/components/ui/page-message"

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
    <PageMessage
      title="You are offline"
      actions={
        <>
          <Button onClick={handleRetry} disabled={checking}>
            {checking ? "Checking connection…" : "Try again"}
          </Button>
          <Link href="/" className={buttonVariants({ variant: "outline" })}>Go to home</Link>
        </>
      }
    >
      AURA needs the internet to search the university&apos;s documents. This page opens again by itself when you are
      back online.
    </PageMessage>
  )
}
