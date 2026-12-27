"use client"

import { useEffect } from "react"
import { RotateCcw } from "lucide-react"

/** Shown in place of a page that failed to render. */
export default function PageError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    window.reportError(error)
  }, [error])

  return (
    <main id="main-content" className="flex min-h-dvh items-center justify-center bg-aura-canvas px-4">
      <div role="alert" className="w-full max-w-sm rounded-2xl border border-border bg-card p-8 text-center shadow-sm">
        <h1 className="text-lg font-semibold text-aura-navy">This page didn&apos;t load</h1>
        <p className="mt-2 text-sm leading-relaxed text-aura-slate">
          Something went wrong on our side, and the team has been told. Your chats are safe.
        </p>
        <div className="mt-6 flex justify-center gap-2 text-sm font-semibold">
          <button type="button" onClick={() => retry()}
            className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-primary px-4 text-primary-foreground hover:bg-action-hover">
            <RotateCcw className="size-4" /> Try again
          </button>
          {/* A full load, in case the page's own code is what failed. */}
          {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
          <a href="/" className="inline-flex min-h-11 items-center rounded-xl border border-border px-4 text-aura-navy hover:bg-aura-surface-subtle">
            Back to chat
          </a>
        </div>
      </div>
    </main>
  )
}
