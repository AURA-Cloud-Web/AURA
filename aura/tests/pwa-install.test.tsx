import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { InstallAppButton, InstallPromptBanner } from "@/components/features/chat-ui/InstallPromptBanner"
import { resetPWAInstallForTests } from "@/hooks/use-pwa-install"

function createInstallEvent(outcome: "accepted" | "dismissed" = "accepted") {
  const prompt = vi.fn(async () => {})
  const event = new Event("beforeinstallprompt", { cancelable: true }) as Event & {
    prompt: () => Promise<void>
    userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>
  }
  event.prompt = prompt
  event.userChoice = Promise.resolve({ outcome, platform: "web" })
  return { event, prompt }
}

function setUserAgent(ua: string) {
  Object.defineProperty(navigator, "userAgent", {
    configurable: true,
    value: ua,
  })
}

const originalUa = navigator.userAgent

beforeEach(() => {
  localStorage.clear()
  setUserAgent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0.0.0")
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false }
  resetPWAInstallForTests()
})

afterEach(() => {
  cleanup()
  setUserAgent(originalUa)
  vi.unstubAllGlobals()
  resetPWAInstallForTests()
})

describe("PWA install UX", () => {
  it("shares the native install prompt across InstallAppButton and InstallPromptBanner", async () => {
    render(
      <>
        <InstallAppButton />
        <InstallPromptBanner inline />
      </>,
    )

    expect(screen.queryByRole("button", { name: "Install app" })).toBeNull()

    const { event, prompt } = createInstallEvent("accepted")
    act(() => {
      window.dispatchEvent(event)
    })

    const buttons = await screen.findAllByRole("button", { name: "Install app" })
    expect(buttons).toHaveLength(2)

    fireEvent.click(buttons[0])
    await waitFor(() => expect(prompt).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.queryByRole("button", { name: "Install app" })).toBeNull())
  })

  it("shows clear first-time welcome install callout even before beforeinstallprompt fires", async () => {
    render(<InstallPromptBanner inline firstTime />)

    expect(await screen.findByText("Welcome to AURA — install as an app")).toBeInTheDocument()
    const howTo = screen.getByRole("button", { name: "How to install" })
    fireEvent.click(howTo)

    expect(screen.getByRole("dialog", { name: "Install AURA as an app", hidden: true })).toBeInTheDocument()
  })

  it("opens iOS Add to Home Screen instructions from InstallAppButton on iOS Safari", async () => {
    setUserAgent("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15")
    render(<InstallAppButton />)

    const button = await screen.findByRole("button", { name: "Install app" })
    fireEvent.click(button)

    const dialog = screen.getByRole("dialog", { name: "Install AURA as an app", hidden: true })
    expect(dialog).toBeInTheDocument()
    expect(screen.getByText(/Add to Home Screen/)).toBeInTheDocument()
  })

  it("dismisses the banner for 14 days without removing the header install button", async () => {
    render(
      <>
        <InstallAppButton />
        <InstallPromptBanner inline />
      </>,
    )

    const { event } = createInstallEvent("dismissed")
    act(() => {
      window.dispatchEvent(event)
    })

    const dismiss = await screen.findByRole("button", { name: "Dismiss install prompt" })
    fireEvent.click(dismiss)

    expect(screen.queryByRole("region", { name: "Install AURA as an app" })).toBeNull()
    expect(screen.getByRole("button", { name: "Install app" })).toBeInTheDocument()
    expect(localStorage.getItem("aura-install-dismissed")).not.toBeNull()
  })
})
