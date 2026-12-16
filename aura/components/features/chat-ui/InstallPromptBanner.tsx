"use client"

import { Download, Share, X } from "lucide-react"
import { usePWAInstall } from "@/hooks/use-pwa-install"

export function InstallPromptBanner({ inline = false }: { inline?: boolean }) {
  const { canInstall, isIos, showInstallUi, promptInstall, dismissPrompt } =
    usePWAInstall()

  if (!showInstallUi) return null

  return (
    <div
      role="status"
      aria-live="polite"
      className={inline ? "flex shrink-0 justify-center p-2" : "pointer-events-none fixed inset-x-0 bottom-0 z-30 flex justify-center p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:p-4"}
    >
      <div className="pointer-events-auto flex w-full max-w-md items-start gap-3 rounded-2xl border border-border bg-card/95 px-4 py-3 text-foreground shadow-[0_14px_38px_-12px_rgba(11,27,59,0.2)] backdrop-blur-md">
        <div className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl bg-accent text-aura-cobalt">
          <Download className="size-4" aria-hidden />
        </div>

        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-foreground">Install AURA</p>
          {isIos && !canInstall ? (
            <p className="mt-0.5 text-xs leading-relaxed text-aura-slate">
              Tap{" "}
              <Share className="inline size-3.5 align-text-bottom text-aura-cobalt" aria-hidden />{" "}
              Share, then <span className="font-medium text-foreground">Add to Home Screen</span>.
            </p>
          ) : (
            <p className="mt-0.5 text-xs leading-relaxed text-aura-slate">
              Add to your home screen for faster access and offline use.
            </p>
          )}

          {canInstall ? (
            <button
              type="button"
              onClick={() => {
                void promptInstall()
              }}
              className="mt-2 inline-flex items-center gap-1.5 rounded-xl bg-primary px-3.5 py-1.5 text-xs font-semibold text-primary-foreground transition-colors hover:bg-action-hover"
            >
              <Download className="size-3.5" aria-hidden />
              Install app
            </button>
          ) : null}
        </div>

        <button
          type="button"
          onClick={dismissPrompt}
          aria-label="Dismiss install prompt"
          className="rounded-lg p-1.5 text-quiet transition-colors hover:bg-aura-surface-muted hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>
    </div>
  )
}
