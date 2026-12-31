import { signOut } from "next-auth/react"

import { browserSubscription, forgetOnServer } from "@/lib/push"

const PERSONAL = ["aura-threads-v3:", "aura-profile-v3:", "aura-active-thread-v3:", "aura-draft-v1:"]

/** Removes what a person's chats, forms and pages left on this device. The account keeps its chats. */
export async function clearThisDevice(): Promise<void> {
  try {
    const keys = Array.from({ length: localStorage.length }, (_, index) => localStorage.key(index) ?? "")
    for (const key of keys) {
      if (PERSONAL.some((start) => key.startsWith(start))) localStorage.removeItem(key)
    }
    sessionStorage.clear()
  } catch {
    // No storage, so nothing was kept.
  }
  try {
    // Pages the service worker keeps for later. Its precache holds only AURA's own files.
    const names = await caches.keys()
    await Promise.all(names.filter((name) => !name.includes("precache")).map((name) => caches.delete(name)))
  } catch {
    // No service worker here.
  }
}

/** Class and booking notices name the person's day, so they stop with the session. */
async function stopNotifications(): Promise<void> {
  const subscription = await browserSubscription()
  if (!subscription) return
  await Promise.allSettled([forgetOnServer(subscription, AbortSignal.timeout(3_000)), subscription.unsubscribe()])
}

/** The one way out of AURA, for every sign-out button. */
export async function signOutHere(): Promise<void> {
  await stopNotifications().catch(() => undefined)
  // The page forgets the account first. A chat that is still open can't save itself again after the clean-up.
  try {
    await signOut({ redirect: false, callbackUrl: "/login" })
  } catch {
    // Offline. What is on this device still goes.
  }
  await clearThisDevice()
  // A full load, so nothing of the account stays in memory either.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.href = "/login"
}
