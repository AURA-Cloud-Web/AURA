"use client"

import { useCallback, useEffect, useSyncExternalStore } from "react"

export interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>
}

const DISMISS_KEY = "aura-install-dismissed"
const DISMISS_DAYS = 14

function readDismissed(): boolean {
  try {
    const raw = localStorage.getItem(DISMISS_KEY)
    if (!raw) return false
    const until = Number(raw)
    return Number.isFinite(until) && Date.now() < until
  } catch {
    return false
  }
}

function detectIos(): boolean {
  if (typeof navigator === "undefined") return false
  const ua = navigator.userAgent
  return (
    /iPad|iPhone|iPod/.test(ua) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)
  )
}

function detectAndroid(): boolean {
  if (typeof navigator === "undefined") return false
  return /Android/i.test(navigator.userAgent)
}

function detectStandalone(): boolean {
  if (typeof window === "undefined") return false
  const standaloneMedia =
    typeof window.matchMedia === "function" &&
    (window.matchMedia("(display-mode: standalone)").matches ||
      window.matchMedia("(display-mode: window-controls-overlay)").matches)
  return Boolean(standaloneMedia || window.navigator.standalone === true)
}

interface PWAInstallSnapshot {
  installPrompt: BeforeInstallPromptEvent | null
  isInstalled: boolean
  installing: boolean
  dismissed: boolean
  isIos: boolean
  isAndroid: boolean
}

const SERVER_SNAPSHOT: PWAInstallSnapshot = {
  installPrompt: null,
  isInstalled: false,
  installing: false,
  dismissed: true,
  isIos: false,
  isAndroid: false,
}

let currentSnapshot: PWAInstallSnapshot = {
  ...SERVER_SNAPSHOT,
}

const listeners = new Set<() => void>()
let windowListenersAttached = false

function emitChange() {
  for (const listener of listeners) {
    listener()
  }
}

function updateSnapshot(patch: Partial<PWAInstallSnapshot>) {
  const next: PWAInstallSnapshot = { ...currentSnapshot, ...patch }
  if (
    next.installPrompt === currentSnapshot.installPrompt &&
    next.isInstalled === currentSnapshot.isInstalled &&
    next.installing === currentSnapshot.installing &&
    next.dismissed === currentSnapshot.dismissed &&
    next.isIos === currentSnapshot.isIos &&
    next.isAndroid === currentSnapshot.isAndroid
  ) {
    return
  }
  currentSnapshot = next
  emitChange()
}

function syncEnvironment() {
  if (typeof window === "undefined") return
  updateSnapshot({
    isInstalled: detectStandalone(),
    dismissed: readDismissed(),
    isIos: detectIos(),
    isAndroid: detectAndroid(),
  })
}

function attachWindowListeners() {
  if (typeof window === "undefined" || windowListenersAttached) return
  windowListenersAttached = true

  window.addEventListener("beforeinstallprompt", (event: Event) => {
    event.preventDefault()
    updateSnapshot({ installPrompt: event as BeforeInstallPromptEvent })
  })

  window.addEventListener("appinstalled", () => {
    updateSnapshot({ installPrompt: null, isInstalled: true, installing: false })
  })

  window.addEventListener("storage", (event: StorageEvent) => {
    if (event.key === null || event.key === DISMISS_KEY) {
      updateSnapshot({ dismissed: readDismissed() })
    }
  })

  syncEnvironment()
}

if (typeof window !== "undefined") {
  attachWindowListeners()
}

function subscribe(listener: () => void) {
  attachWindowListeners()
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function getSnapshot(): PWAInstallSnapshot {
  return currentSnapshot
}

function getServerSnapshot(): PWAInstallSnapshot {
  return SERVER_SNAPSHOT
}

export function resetPWAInstallForTests() {
  currentSnapshot = {
    installPrompt: null,
    isInstalled: false,
    installing: false,
    dismissed: false,
    isIos: false,
    isAndroid: false,
  }
  emitChange()
}

export function usePWAInstall() {
  const state = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot)

  useEffect(() => {
    attachWindowListeners()
    syncEnvironment()

    const media =
      typeof window.matchMedia === "function"
        ? window.matchMedia("(display-mode: standalone)")
        : null
    const onDisplayChange = () => syncEnvironment()
    media?.addEventListener("change", onDisplayChange)

    return () => {
      media?.removeEventListener("change", onDisplayChange)
    }
  }, [])

  const promptInstall = useCallback(async () => {
    const promptEvent = currentSnapshot.installPrompt
    if (!promptEvent) return false
    updateSnapshot({ installing: true })
    try {
      await promptEvent.prompt()
      const { outcome } = await promptEvent.userChoice
      updateSnapshot({
        installPrompt: null,
        installing: false,
        ...(outcome === "accepted" ? { isInstalled: true } : {}),
      })
      return outcome === "accepted"
    } catch {
      updateSnapshot({ installPrompt: null, installing: false })
      return false
    }
  }, [])

  const dismissPrompt = useCallback(() => {
    const until = Date.now() + DISMISS_DAYS * 24 * 60 * 60 * 1000
    try {
      localStorage.setItem(DISMISS_KEY, String(until))
    } catch {
      /* storage unavailable */
    }
    updateSnapshot({ dismissed: true })
  }, [])

  const canInstall = Boolean(state.installPrompt) && !state.isInstalled
  // Chromium: native install sheet. iOS Safari: show Add to Home Screen tips.
  const showInstallUi =
    !state.isInstalled && !state.dismissed && (canInstall || state.isIos)

  return {
    canInstall,
    isInstalled: state.isInstalled,
    installing: state.installing,
    isIos: state.isIos,
    isAndroid: state.isAndroid,
    dismissed: state.dismissed,
    showInstallUi,
    promptInstall,
    dismissPrompt,
  }
}

declare global {
  interface Navigator {
    standalone?: boolean
  }
}
