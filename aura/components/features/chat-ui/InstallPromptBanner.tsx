"use client"

import { useState } from "react"
import { CheckCircle2, Download, Share, Smartphone, X } from "lucide-react"
import { usePWAInstall } from "@/hooks/use-pwa-install"
import { BrandMark } from "@/components/ui/brand-mark"
import { Button } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { cn } from "@/lib/utils"

interface InstallAppDialogProps {
  open: boolean
  onClose: () => void
}

export function InstallAppDialog({ open, onClose }: InstallAppDialogProps) {
  if (!open) return null
  return <InstallAppDialogContent onClose={onClose} />
}

function InstallAppDialogContent({ onClose }: { onClose: () => void }) {
  const { canInstall, isInstalled, installing, isIos, isAndroid, promptInstall } = usePWAInstall()

  return (
    <Dialog
      label="Install AURA as an app"
      onClose={onClose}
      className="m-auto w-[min(92vw,26rem)] rounded-2xl p-6 shadow-xl"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <BrandMark className="size-9 shrink-0" />
          <div>
            <h2 className="text-lg font-semibold tracking-tight text-foreground">Install AURA as an app</h2>
            <p className="text-xs text-aura-slate">One-tap launch from your device</p>
          </div>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close install guide">
          <X className="size-4" />
        </Button>
      </div>

      <p className="mt-3 text-sm leading-relaxed text-aura-slate">
        Open AURA straight from your home screen or desktop dock for faster access, class reminders, and offline draft support.
      </p>

      {isInstalled ? (
        <div className="mt-4 flex items-center gap-2 rounded-xl bg-accent px-3.5 py-3 text-sm font-medium text-aura-cobalt-hover">
          <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
          AURA is already installed on this device.
        </div>
      ) : canInstall ? (
        <div className="mt-5 flex items-center justify-end gap-2">
          <Button variant="outline" onClick={onClose}>Not now</Button>
          <Button
            disabled={installing}
            onClick={async () => {
              const accepted = await promptInstall()
              if (accepted) onClose()
            }}
          >
            <Download aria-hidden="true" />
            {installing ? "Installing…" : "Install app"}
          </Button>
        </div>
      ) : (
        <>
          <div className="mt-4 rounded-xl border border-border bg-muted/50 px-4 py-3 text-sm text-foreground">
            {isIos ? (
              <ol className="list-decimal space-y-2 pl-4 text-xs leading-relaxed text-aura-navy-soft">
                <li>Open AURA in <span className="font-semibold text-foreground">Safari</span>.</li>
                <li>
                  Tap the <Share className="inline size-3.5 align-text-bottom text-aura-cobalt" aria-hidden="true" />{" "}
                  <span className="font-semibold text-foreground">Share</span> button in the toolbar.
                </li>
                <li>Scroll down and tap <span className="font-semibold text-foreground">Add to Home Screen</span>, then <span className="font-semibold text-foreground">Add</span>.</li>
              </ol>
            ) : isAndroid ? (
              <ol className="list-decimal space-y-2 pl-4 text-xs leading-relaxed text-aura-navy-soft">
                <li>Tap your browser menu (<span className="font-semibold text-foreground">⋮</span>) in the top-right corner.</li>
                <li>Tap <span className="font-semibold text-foreground">Install app</span> or <span className="font-semibold text-foreground">Add to Home screen</span>.</li>
              </ol>
            ) : (
              <ol className="list-decimal space-y-2 pl-4 text-xs leading-relaxed text-aura-navy-soft">
                <li>In Chrome or Edge, click the <span className="font-semibold text-foreground">Install</span> icon in the address bar (or open the browser menu → <span className="font-semibold text-foreground">Install AURA…</span>).</li>
                <li>In Safari on Mac, choose <span className="font-semibold text-foreground">File</span> → <span className="font-semibold text-foreground">Add to Dock</span>.</li>
              </ol>
            )}
          </div>
          <div className="mt-5 flex justify-end">
            <Button onClick={onClose}>Got it</Button>
          </div>
        </>
      )}
    </Dialog>
  )
}

interface InstallAppButtonProps {
  className?: string
  showAlwaysWhenNotInstalled?: boolean
}

export function InstallAppButton({
  className,
  showAlwaysWhenNotInstalled = false,
}: InstallAppButtonProps) {
  const { canInstall, isInstalled, installing, isIos, promptInstall } = usePWAInstall()
  const [guideOpen, setGuideOpen] = useState(false)

  const visible = !isInstalled && (showAlwaysWhenNotInstalled || canInstall || isIos)
  if (!visible) return null

  return (
    <>
      <button
        type="button"
        disabled={installing}
        onClick={() => {
          if (canInstall) {
            void promptInstall()
          } else {
            setGuideOpen(true)
          }
        }}
        aria-label="Install app"
        className={cn(
          "inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border border-aura-cobalt/25 bg-accent/65 px-2.5 text-xs font-semibold text-aura-cobalt-hover transition-colors hover:bg-accent disabled:opacity-60 sm:px-3",
          className,
        )}
      >
        <Smartphone className="size-4 shrink-0" aria-hidden="true" />
        <span className="hidden min-[370px]:inline sm:hidden">Install</span>
        <span className="hidden sm:inline">{installing ? "Installing…" : "Install app"}</span>
      </button>
      <InstallAppDialog open={guideOpen} onClose={() => setGuideOpen(false)} />
    </>
  )
}

interface InstallPromptBannerProps {
  inline?: boolean
  firstTime?: boolean
  className?: string
}

export function InstallPromptBanner({
  inline = false,
  firstTime = false,
  className,
}: InstallPromptBannerProps) {
  const {
    canInstall,
    isInstalled,
    installing,
    isIos,
    dismissed,
    showInstallUi,
    promptInstall,
    dismissPrompt,
  } = usePWAInstall()
  const [guideOpen, setGuideOpen] = useState(false)

  const visible = !isInstalled && !dismissed && (showInstallUi || firstTime)
  if (!visible) return null

  return (
    <>
      <div
        role="region"
        aria-label="Install AURA as an app"
        className={cn(
          "flex w-full flex-wrap items-center gap-x-3 gap-y-2.5 rounded-2xl border border-aura-cobalt/20 bg-accent/45 px-3.5 py-2.5 text-foreground",
          inline ? "" : "mx-auto max-w-3xl",
          className,
        )}
      >
        <div className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-card text-aura-cobalt shadow-2xs ring-1 ring-border">
          <Smartphone className="size-4" aria-hidden="true" />
        </div>

        <div className="min-w-[12rem] flex-1">
          <p className="text-sm font-semibold text-foreground">
            {firstTime ? "Welcome to AURA — install as an app" : "Install AURA as an app"}
          </p>
          <p className="mt-0.5 text-xs leading-relaxed text-aura-slate">
            {isIos && !canInstall ? (
              <>
                Tap <Share className="inline size-3.5 align-text-bottom text-aura-cobalt" aria-hidden="true" />{" "}
                Share, then <span className="font-medium text-foreground">Add to Home Screen</span> for quick access.
              </>
            ) : canInstall ? (
              "Add AURA to your home screen for one-tap access, class reminders, and saved offline drafts."
            ) : (
              "Add AURA to your home screen or desktop from your browser menu for one-tap access."
            )}
          </p>
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-1">
          {canInstall ? (
            <Button
              size="sm"
              disabled={installing}
              onClick={() => {
                void promptInstall()
              }}
            >
              <Download aria-hidden="true" />
              <span>{installing ? "Installing…" : "Install app"}</span>
            </Button>
          ) : (
            <Button size="sm" variant="outline" onClick={() => setGuideOpen(true)}>
              How to install
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            onClick={dismissPrompt}
            aria-label="Dismiss install prompt"
          >
            <X className="size-4" />
          </Button>
        </div>
      </div>

      <InstallAppDialog open={guideOpen} onClose={() => setGuideOpen(false)} />
    </>
  )
}
