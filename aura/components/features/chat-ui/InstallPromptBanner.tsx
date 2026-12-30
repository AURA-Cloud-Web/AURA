"use client"

import { Download, Share, X } from "lucide-react"
import { usePWAInstall } from "@/hooks/use-pwa-install"
import { Button } from "@/components/ui/button"

export function InstallPromptBanner({ inline = false }: { inline?: boolean }) {
  const { canInstall, isIos, showInstallUi, promptInstall, dismissPrompt } =
    usePWAInstall()

  if (!showInstallUi) return null

  return (
    <div
      role="status"
      aria-live="polite"
      className={inline ? "flex shrink-0 justify-center p-2" : "pointer-events-none fixed inset-x-0 bottom-[calc(4rem+env(safe-area-inset-bottom))] z-30 flex justify-center p-3 lg:bottom-0 lg:justify-end lg:p-6"}
    >
      <div className="pointer-events-auto flex w-full max-w-sm items-start gap-3 rounded-2xl border border-input bg-card px-4 py-3 text-foreground shadow-lg">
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
              Open it from your home screen, even without internet.
            </p>
          )}

          {canInstall ? (
            <Button size="sm" className="mt-2"
              onClick={() => {
                void promptInstall()
              }}
             
            >
              <Download className="size-3.5" aria-hidden />
              Install app
            </Button>
          ) : null}
        </div>

        <Button variant="ghost" size="icon"
          onClick={dismissPrompt}
          aria-label="Dismiss install prompt"
         
        >
          <X className="size-4" />
        </Button>
      </div>
    </div>
  )
}
